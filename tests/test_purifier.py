"""End-to-end test of the purifier bridge against a real MQTT broker and a simulated purifier.
Needs a broker on localhost:1883. Run: python tests/test_purifier.py"""
import asyncio, json, sys
sys.path.insert(0, "purifier")
import purifier
import aiomqtt

STATUS = {"D01S03": "Living room", "D01S05": "AC0950/10", "D01S0D": "688001001366", "D01S12": "0.3.3",
          "D03102": 1, "D0310C": 0, "D0310D": 1, "D03221": 1, "D03120": 1, "D0540E": 8665, "D05408": 9600,
          "D0520D": 0, "D05207": 720, "D03103": 0, "D03130": 100, "D01102": 0, "D01107": 0, "rssi": -43}

class FakeClient:
    def __init__(self): self.status = dict(STATUS); self.changed = asyncio.Event(); self.sent = []
    @classmethod
    async def create(cls, host, port=5683, **kw): FakeClient.inst = cls(); return FakeClient.inst
    async def observe_status(self, **kw):
        yield dict(self.status)
        while True:
            await self.changed.wait(); self.changed.clear(); yield dict(self.status)
    async def set_control_values(self, data, **kw):
        self.sent.append(data); self.status.update(data); self.changed.set(); return True
    async def shutdown(self): pass

purifier.Client = FakeClient

class Flaky(FakeClient):
    """Each connection follows the next step of a script: what a lost packet does to the real client."""
    script = []                       # "silent": no first status, ever; "drop": one status, then the renewal times out
    async def observe_status(self, **kw):
        step = Flaky.script.pop(0) if Flaky.script else "good"
        if step == "silent":
            await asyncio.Event().wait()
        yield dict(self.status)
        if step == "drop":
            await asyncio.sleep(0.3); raise TimeoutError
        await asyncio.Event().wait()
    @classmethod
    async def create(cls, host, port=5683, **kw): return cls()

async def flaky(script, seconds, offline_after):
    """The availability messages and state count seen while the bridge lives through a script."""
    purifier.Client, Flaky.script = Flaky, list(script)
    purifier.FIRST_STATUS_TIMEOUT, purifier.OFFLINE_AFTER, purifier.FIRST_RETRY = 0.5, offline_after, 0.1
    purifier.QUICK_RETRY_MAX = 0.2
    seen, states = [], 0
    async with aiomqtt.Client("127.0.0.1", 1883, identifier="observer2") as obs:
        await obs.publish("home/flaky/purifier/availability", retain=True)
        await obs.publish("home/flaky/purifier/state", retain=True)
        await obs.subscribe("home/flaky/purifier/#")
        cfg = {"hostname": "127.0.0.1", "port": 1883, "identifier": "bridge-flaky"}
        bridge = asyncio.create_task(purifier.Bridge("192.0.2.1", "flaky", cfg).run())
        try:
            async with asyncio.timeout(seconds):
                async for m in obs.messages:
                    if str(m.topic).endswith("availability") and m.payload: seen.append(m.payload.decode())
                    if str(m.topic).endswith("state") and m.payload: states += 1
        except TimeoutError: pass
    bridge.cancel()
    return seen, states

async def main():
    cfg = {"hostname": "127.0.0.1", "port": 1883, "identifier": "bridge-test"}
    bridge = asyncio.create_task(purifier.Bridge("192.0.2.1", "living_room", cfg).run())
    got = {}
    async with aiomqtt.Client("127.0.0.1", 1883, identifier="observer") as obs:
        await obs.subscribe("homeassistant/#"); await obs.subscribe("home/living_room/purifier/#")
        async def collect(seconds):
            try:
                async with asyncio.timeout(seconds):
                    async for m in obs.messages: got[str(m.topic)] = m.payload.decode()
            except TimeoutError: pass
        await collect(3)
        disc = [t for t in got if t.startswith("homeassistant/")]
        state = json.loads(got["home/living_room/purifier/state"])
        checks = {
            "9 entities announced": len(disc) == 9,
            "online": got.get("home/living_room/purifier/availability") == "online",
            "power ON, preset auto": state["power"] == "ON" and state["preset"] == "auto",
            "filter 90%, pre-filter 0%": state["filter_pct"] == 90 and state["prefilter_pct"] == 0,
            "pm25 1": state["pm25"] == 1,
        }
        await obs.publish("home/living_room/purifier/set/preset", "turbo")
        await obs.publish("home/living_room/purifier/set/power", "OFF")
        await obs.publish("home/living_room/purifier/set/preset", "warp speed")   # must be ignored
        await collect(2)
        state = json.loads(got["home/living_room/purifier/state"])
        checks["commands reached the purifier"] = FakeClient.inst.sent == [{"D0310C": 18}, {"D03102": 0}]
        checks["state updated: turbo, OFF"] = state["preset"] == "turbo" and state["power"] == "OFF"
        fan = json.loads(got[[t for t in disc if "/fan/" in t][0]])
        checks["fan has presets"] = fan["preset_modes"] == ["auto", "sleep", "turbo"]
    bridge.cancel()
    seen, states = await flaky(["silent"], 3, offline_after=5)
    checks["a lost first status is retried"] = states >= 1
    seen, states = await flaky(["drop", "drop"], 3, offline_after=5)
    checks["short drops stay online"] = states >= 3 and "offline" not in seen
    seen, states = await flaky(["silent"] * 4 + ["good"], 7, offline_after=1)
    checks["a long outage shows offline, then online"] = "offline" in seen and seen[-1] == "online"
    seen, states = await flaky(["silent"] * 6 + ["good"], 6, offline_after=60)
    checks["retries stay quick during a quiet spell"] = states >= 1 and "offline" not in seen
    for k, v in checks.items(): print("ok  " if v else "FAIL", k)
    print(f"{sum(checks.values())}/{len(checks)} passed")
asyncio.run(main())
