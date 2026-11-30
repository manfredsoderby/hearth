"""Hearth purifier bridge: a Philips air purifier (encrypted CoAP, local only) <-> Home Assistant over MQTT.

Reads the purifier's status as it changes (CoAP observe), publishes it on home/<room>/purifier/state,
announces the entities to Home Assistant with MQTT discovery, and carries commands back to the purifier.
Nothing leaves the local network.
"""

import asyncio
import json
import logging
import os
import socket
import time

import aiomqtt
from philips_airctrl.coap.client import Client

log = logging.getLogger("purifier")

PRESETS = {"auto": 0, "sleep": 17, "turbo": 18}
OFFLINE_AFTER = 120   # seconds the stream may stay down before the purifier is shown offline
FIRST_STATUS_TIMEOUT = 20   # seconds to wait for the first status of a new stream
PRESET_NAMES = {v: k for k, v in PRESETS.items()}


def readable(raw: dict) -> dict:
    """The device's coded status as plain fields. Codes confirmed on an AC0950/10 (firmware 0.3.3)."""
    def pct(left, total):
        return round(100 * left / total) if isinstance(left, int) and isinstance(total, int) and total else None
    return {
        "power": "ON" if raw.get("D03102") == 1 else "OFF",
        "preset": PRESET_NAMES.get(raw.get("D0310C"), "manual"),
        "fan_speed": raw.get("D0310D"),
        "pm25": raw.get("D03221"),
        "allergen_index": raw.get("D03120"),
        "filter_hours": raw.get("D0540E"),
        "filter_pct": pct(raw.get("D0540E"), raw.get("D05408")),
        "prefilter_hours": raw.get("D0520D"),
        "prefilter_pct": pct(raw.get("D0520D"), raw.get("D05207")),
        "child_lock": "ON" if raw.get("D03103") == 1 else "OFF",
        "beep": "ON" if raw.get("D03130") == 100 else "OFF",
        "error_code": raw.get("D01102"),
        "warning_code": raw.get("D01107"),
        "rssi": raw.get("rssi"),
        "firmware": raw.get("D01S12"),
        "model": raw.get("D01S05"),
        "name": raw.get("D01S03"),
        "serial": raw.get("D01S0D"),
    }


def command_to_values(entity: str, payload: str) -> dict | None:
    """An MQTT command as the purifier's control values, or None if it isn't understood."""
    p = payload.strip()
    if entity == "power":
        return {"D03102": 1 if p.upper() == "ON" else 0} if p.upper() in ("ON", "OFF") else None
    if entity == "preset":
        return {"D0310C": PRESETS[p.lower()]} if p.lower() in PRESETS else None
    if entity == "child_lock":
        return {"D03103": 1 if p.upper() == "ON" else 0} if p.upper() in ("ON", "OFF") else None
    if entity == "beep":
        return {"D03130": 100 if p.upper() == "ON" else 0} if p.upper() in ("ON", "OFF") else None
    return None


def discovery(base: str, room: str, info: dict) -> list[tuple[str, dict]]:
    """Home Assistant MQTT discovery messages: one device, its sensors and controls."""
    uid = f"hearth_purifier_{(info.get('serial') or room).lower()}"
    device = {"identifiers": [uid], "name": "Air purifier", "manufacturer": "Philips",
              "model": info.get("model") or "Air purifier", "sw_version": info.get("firmware"),
              "suggested_area": room.replace("_", " ").title()}
    common = {"state_topic": f"{base}/state", "availability_topic": f"{base}/availability",
              "device": device}
    out = []

    def add(component, key, cfg):
        out.append((f"homeassistant/{component}/{uid}/{key}/config",
                    {**common, "unique_id": f"{uid}_{key}", "object_id": f"air_purifier_{key}", **cfg}))

    add("fan", "fan", {"name": None, "command_topic": f"{base}/set/power",
                       "state_value_template": "{{ value_json.power }}",
                       "preset_modes": list(PRESETS), "preset_mode_command_topic": f"{base}/set/preset",
                       "preset_mode_value_template": "{{ value_json.preset }}"})
    add("sensor", "pm25", {"name": "PM2.5", "device_class": "pm25", "unit_of_measurement": "µg/m³",
                           "state_class": "measurement", "value_template": "{{ value_json.pm25 }}"})
    add("sensor", "allergen_index", {"name": "Allergen index", "icon": "mdi:flower-pollen",
                                     "state_class": "measurement", "value_template": "{{ value_json.allergen_index }}"})
    add("sensor", "filter", {"name": "Filter remaining", "unit_of_measurement": "%", "icon": "mdi:air-filter",
                             "value_template": "{{ value_json.filter_pct }}",
                             "json_attributes_topic": f"{base}/state",
                             "json_attributes_template": "{{ {'hours_left': value_json.filter_hours} | tojson }}"})
    add("sensor", "prefilter", {"name": "Pre-filter remaining", "unit_of_measurement": "%", "icon": "mdi:air-filter",
                                "value_template": "{{ value_json.prefilter_pct }}",
                                "json_attributes_topic": f"{base}/state",
                                "json_attributes_template": "{{ {'hours_left': value_json.prefilter_hours} | tojson }}"})
    add("switch", "child_lock", {"name": "Child lock", "icon": "mdi:lock", "command_topic": f"{base}/set/child_lock",
                                 "value_template": "{{ value_json.child_lock }}", "entity_category": "config"})
    add("switch", "beep", {"name": "Beep", "icon": "mdi:volume-high", "command_topic": f"{base}/set/beep",
                           "value_template": "{{ value_json.beep }}", "entity_category": "config"})
    add("sensor", "rssi", {"name": "Signal strength", "device_class": "signal_strength", "unit_of_measurement": "dBm",
                           "value_template": "{{ value_json.rssi }}", "entity_category": "diagnostic"})
    add("sensor", "error", {"name": "Error code", "icon": "mdi:alert-circle-outline",
                            "value_template": "{{ value_json.error_code }}", "entity_category": "diagnostic"})
    return out


class Bridge:
    def __init__(self, host: str, room: str, mqtt_cfg: dict):
        self.host, self.room, self.mqtt_cfg = host, room, mqtt_cfg
        self.base = f"home/{room}/purifier"
        self.client: Client | None = None
        self.announced = False
        self.last_seen = 0.0
        self.online = None   # unknown until the first status or failure

    async def run(self):
        while True:   # MQTT connection loop
            try:
                async with aiomqtt.Client(will=aiomqtt.Will(f"{self.base}/availability", "offline", retain=True),
                                          **self.mqtt_cfg) as mqtt:
                    log.info("Connected to MQTT")
                    self.announced = False
                    await mqtt.subscribe(f"{self.base}/set/#")
                    await asyncio.gather(self.device_loop(mqtt), self.command_loop(mqtt))
            except aiomqtt.MqttError as e:
                log.warning("MQTT connection lost (%s); retrying in 10 s", e)
                await asyncio.sleep(10)

    async def set_online(self, mqtt, online: bool):
        """Publish availability only when it changes."""
        if online != self.online:
            self.online = online
            await mqtt.publish(f"{self.base}/availability", "online" if online else "offline", retain=True)
            if not online:
                log.warning("Purifier marked offline")

    async def device_loop(self, mqtt):
        """Keeps the status stream open. A dropped stream (usually a renewal the purifier didn't answer in time)
        is reopened quietly; the purifier is only shown offline if reopening fails, or if the stream has been
        down for OFFLINE_AFTER seconds. (Silence alone isn't a fault: the library skips renewals whose status is
        unchanged, so a quiet purifier sends nothing for minutes.)"""
        backoff = 1
        down_since = None
        while True:
            try:
                self.client = await asyncio.wait_for(Client.create(host=self.host), timeout=15)
                stream = aiter(self.client.observe_status())
                # The first status has no time limit inside the library; a purifier that misses that request
                # would leave the bridge waiting forever, so give it FIRST_STATUS_TIMEOUT seconds, then retry.
                first_raw = await asyncio.wait_for(anext(stream), timeout=FIRST_STATUS_TIMEOUT)

                async def statuses():
                    yield first_raw
                    async for later in stream:
                        yield later

                async for raw in statuses():
                    state = readable(raw)
                    self.last_seen = time.time()
                    if down_since is not None:
                        log.info("Purifier stream back after %.0f s", time.time() - down_since)
                    elif not self.announced:
                        log.info("Connected to the purifier at %s", self.host)
                    down_since, backoff = None, 1
                    if not self.announced:
                        for topic, cfg in discovery(self.base, self.room, state):
                            await mqtt.publish(topic, json.dumps(cfg), retain=True)
                        self.announced = True
                        log.info("Announced %s (%s, firmware %s) to Home Assistant",
                                 state["name"], state["model"], state["firmware"])
                    await mqtt.publish(f"{self.base}/state", json.dumps(state), retain=True)
                    await self.set_online(mqtt, True)
                raise ConnectionError("status stream ended")
            except aiomqtt.MqttError:
                raise
            except Exception as e:  # renewal timeouts, unreachable device, protocol hiccups
                kind = type(e).__name__
                first = down_since is None
                down_since = down_since or time.time()
                down_for = time.time() - down_since
                await self._close()
                if first and self.online:
                    log.info("Purifier stream dropped (%s%s); reconnecting quietly", kind, f": {e}" if str(e) else "")
                else:
                    log.warning("Purifier reconnect failed (%s%s), down %.0f s; retrying in %d s",
                                kind, f": {e}" if str(e) else "", down_for, backoff)
                    await self.set_online(mqtt, False)
                if down_for >= OFFLINE_AFTER:
                    await self.set_online(mqtt, False)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2 if backoff > 1 else 5, 120)

    async def command_loop(self, mqtt):
        async for msg in mqtt.messages:
            entity = str(msg.topic).rsplit("/", 1)[-1]
            payload = msg.payload.decode(errors="replace") if isinstance(msg.payload, bytes) else str(msg.payload)
            values = command_to_values(entity, payload)
            if values is None:
                log.warning("Ignored unknown command %s=%r", entity, payload)
                continue
            if self.client is None:
                log.warning("Command %s=%r dropped: purifier not connected", entity, payload)
                continue
            try:
                ok = await asyncio.wait_for(self.client.set_control_values(values), timeout=20)
                log.info("Command %s=%s -> %s", entity, payload, "ok" if ok else "refused by the purifier")
            except Exception as e:
                log.warning("Command %s=%s failed: %s", entity, payload, e)

    async def _close(self):
        if self.client is not None:
            try:
                await self.client.shutdown()
            except Exception:
                pass
            self.client = None


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("coap").setLevel(logging.WARNING)
    host = os.environ.get("PURIFIER_HOST", "").strip()
    if not host:
        raise SystemExit("Set the purifier's IP address on the Configuration tab.")
    mqtt_host = os.environ.get("MQTT_HOST") or "core-mosquitto"
    try:
        socket.getaddrinfo(mqtt_host, None)
    except socket.gaierror:
        log.info("MQTT host %s not resolvable on the host network; using 127.0.0.1", mqtt_host)
        mqtt_host = "127.0.0.1"
    mqtt_cfg = {"hostname": mqtt_host,
                "port": int(os.environ.get("MQTT_PORT") or 1883),
                "username": os.environ.get("MQTT_USER") or None,
                "password": os.environ.get("MQTT_PASSWORD") or None,
                "identifier": "hearth-purifier"}
    room = (os.environ.get("PURIFIER_ROOM") or "living_room").strip().lower().replace(" ", "_")
    asyncio.run(Bridge(host, room, mqtt_cfg).run())


if __name__ == "__main__":
    main()
