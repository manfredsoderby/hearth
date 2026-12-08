"""Hearth Metrics: a read-only snapshot of what the hub is doing, written to a shared folder.

Every minute it reads, and never changes:
  - each Assist run's timings (how long speech-to-text, thinking and the voice took), without any words said;
  - warnings and errors from Home Assistant's log;
  - the state of devices and sensors;
  - the hub's apps and versions;
  - the hub's own hardware (processor, memory, load, temperature, disk) from the kernel's counters,
    and Metrics' own cost; one line a minute into hardware-YYYY-MM-DD.csv.
It writes report.json (the latest snapshot plus 24-hour figures) and runs.jsonl (one line per Assist run).

Read-only by construction: HTTP calls are GET only, and only the websocket commands in READ_COMMANDS are sent.
"""

import asyncio
import json
import logging
import os
import re
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

log = logging.getLogger("metrics")

READ_COMMANDS = {
    "assist_pipeline/pipeline/list",
    "assist_pipeline/pipeline_debug/list",
    "assist_pipeline/pipeline_debug/get",
    "system_log/list",
    "config/device_registry/list",
    "config/entity_registry/list",
    "config/area_registry/list",
}
DOMAINS = {"sensor", "binary_sensor", "light", "switch", "fan", "media_player", "assist_satellite",
           "update", "climate", "cover", "lock"}


def parse_ts(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def secs(a, b):
    return round((b - a).total_seconds(), 3) if a and b else None


def summarize_run(pipeline_name: str, run_id: str, events: list) -> dict:
    """One Assist run as timings and outcomes. No words are copied: only lengths, counts and fixed codes."""
    first = {}
    first_words = streaming = None
    role = None
    reply_chars = 0
    tools = []
    processed_locally = response_type = error = None
    for ev in events:
        etype, data, ts = ev.get("type"), ev.get("data") or {}, parse_ts(ev.get("timestamp"))
        first.setdefault(etype, ts)
        if etype == "intent-progress":
            if data.get("tts_start_streaming") and streaming is None:
                streaming = ts
            delta = data.get("chat_log_delta") or {}
            role = delta.get("role", role)
            for call in delta.get("tool_calls") or []:
                tools.append(str(call.get("tool_name", "?")) if isinstance(call, dict) else "?")
            if role == "assistant" and delta.get("content"):
                reply_chars += len(delta["content"])
                if first_words is None:
                    first_words = ts
        elif etype == "intent-end":
            processed_locally = data.get("processed_locally")
            response = (data.get("intent_output") or {}).get("response") or {}
            response_type = response.get("response_type")
            if not reply_chars:
                speech = ((response.get("speech") or {}).get("plain") or {}).get("speech") or ""
                reply_chars = len(speech)
        elif etype == "error":
            error = {"code": data.get("code"), "message": str(data.get("message", ""))[:200]}

    heard = first.get("stt-vad-end") or first.get("stt-end")
    voice_starts = streaming or first.get("tts-end") or first.get("intent-end")
    return {
        "run_id": run_id,
        "pipeline": pipeline_name,
        "started": (first.get("run-start") or heard).isoformat() if (first.get("run-start") or heard) else None,
        "handled": "locally" if processed_locally else ("claude" if processed_locally is False else None),
        "result": response_type,
        "error": error,
        # seconds
        "speech_to_text": secs(first.get("stt-vad-end"), first.get("stt-end")) if first.get("stt-vad-end")
        else secs(first.get("stt-start"), first.get("stt-end")),
        "thinking_to_first_words": secs(first.get("intent-start"), first_words),
        "thinking_total": secs(first.get("intent-start"), first.get("intent-end")),
        "voice_streamed": streaming is not None,
        "wait_after_you_stop": secs(heard, voice_starts),
        "total": secs(first.get("run-start"), first.get("run-end")),
        "reply_chars": reply_chars,
        "tools": tools,
    }


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 2)


def day_figures(runs: list, now: datetime) -> dict:
    recent = [r for r in runs if (s := parse_ts(r.get("started"))) and now - s <= timedelta(hours=24)]
    waits = [r["wait_after_you_stop"] for r in recent if r.get("wait_after_you_stop") is not None]
    claude = [r for r in recent if r.get("handled") == "claude"]
    local = [r for r in recent if r.get("handled") == "locally"]

    def med(rs, key):
        v = [r[key] for r in rs if r.get(key) is not None]
        return round(statistics.median(v), 2) if v else None

    fig = {
        "requests": len(recent),
        "handled_locally": len(local),
        "sent_to_claude": len(claude),
        "errors": sum(1 for r in recent if r.get("error")),
        "typical_wait_s": round(statistics.median(waits), 2) if waits else None,
        "slowest_5pct_wait_s": percentile(waits, 0.95),
        "within_2s_pct": round(100 * sum(w <= 2 for w in waits) / len(waits)) if waits else None,
        "typical_speech_to_text_s": med(recent, "speech_to_text"),
        "typical_claude_first_words_s": med(claude, "thinking_to_first_words"),
        "typical_local_wait_s": med(local, "wait_after_you_stop"),
    }
    lines = []
    if fig["requests"]:
        lines.append(f"{fig['requests']} requests in the last 24 hours: {fig['handled_locally']} handled on the hub, "
                     f"{fig['sent_to_claude']} sent to Claude, {fig['errors']} errors.")
        if waits:
            lines.append(f"After you stop talking she typically starts after {fig['typical_wait_s']} s; "
                         f"{fig['within_2s_pct']}% of replies started within 2 s.")
    else:
        lines.append("No requests in the last 24 hours.")
    fig["in_words"] = lines
    return fig


class HubHardware:
    """The hub's own hardware, read straight from the kernel's counters (no Home Assistant integration).
    Reading a few small files once a minute costs next to nothing; nothing is stored in Home Assistant."""

    def __init__(self, proc="/proc", sys_root="/sys", disk_path="/data"):
        self.proc, self.sys, self.disk_path = Path(proc), Path(sys_root), disk_path
        self.prev_cpu = None
        self.prev_self = None

    def _cpu_times(self):
        parts = (self.proc / "stat").read_text().splitlines()[0].split()[1:]
        vals = [int(x) for x in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)        # idle + iowait
        return sum(vals[:8]), idle

    def _self_ticks(self):
        f = (self.proc / "self" / "stat").read_text()
        fields = f[f.rindex(")") + 2:].split()
        return int(fields[11]) + int(fields[12])                 # utime + stime

    def temperatures(self):
        temps = {}
        for zone in sorted((self.sys / "class" / "thermal").glob("thermal_zone*")):
            try:
                kind = (zone / "type").read_text().strip()
                temps[kind] = round(int((zone / "temp").read_text()) / 1000, 1)
            except (OSError, ValueError):
                continue
        for mon in sorted((self.sys / "class" / "hwmon").glob("hwmon*")):
            try:
                name = (mon / "name").read_text().strip()
            except OSError:
                continue
            for t in sorted(mon.glob("temp*_input")):
                try:
                    label_file = t.with_name(t.name.replace("_input", "_label"))
                    label = label_file.read_text().strip() if label_file.exists() else t.name.split("_")[0]
                    temps[f"{name} {label}"] = round(int(t.read_text()) / 1000, 1)
                except (OSError, ValueError):
                    continue
        return temps

    def read(self, now_mono=None):
        now_mono = time.monotonic() if now_mono is None else now_mono
        out = {}
        try:
            total, idle = self._cpu_times()
            if self.prev_cpu:
                dt, di = total - self.prev_cpu[0], idle - self.prev_cpu[1]
                out["cpu_pct"] = round(100 * (dt - di) / dt, 1) if dt > 0 else None
            else:
                out["cpu_pct"] = None                                 # needs two readings
            self.prev_cpu = (total, idle)
            out["cores"] = sum(1 for line in (self.proc / "stat").read_text().splitlines()
                               if line.startswith("cpu") and line[3:4].isdigit())
        except (OSError, ValueError, IndexError) as e:
            out["cpu_error"] = str(e)
        try:
            mem = {}
            for line in (self.proc / "meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                mem[k] = int(v.split()[0])                            # kB
            total_kb, avail_kb = mem["MemTotal"], mem.get("MemAvailable", mem.get("MemFree", 0))
            out["memory_used_pct"] = round(100 * (total_kb - avail_kb) / total_kb, 1)
            out["memory_used_mb"] = round((total_kb - avail_kb) / 1024)
            out["memory_total_mb"] = round(total_kb / 1024)
            out["swap_used_mb"] = round((mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) / 1024)
        except (OSError, ValueError, KeyError) as e:
            out["memory_error"] = str(e)
        try:
            load = (self.proc / "loadavg").read_text().split()
            out["load_1m"], out["load_5m"], out["load_15m"] = float(load[0]), float(load[1]), float(load[2])
        except (OSError, ValueError, IndexError):
            pass
        try:
            out["uptime_h"] = round(float((self.proc / "uptime").read_text().split()[0]) / 3600, 1)
        except (OSError, ValueError, IndexError):
            pass
        try:
            st = os.statvfs(self.disk_path)
            total_b, free_b = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
            out["disk_used_pct"] = round(100 * (total_b - free_b) / total_b, 1) if total_b else None
            out["disk_free_gb"] = round(free_b / 1e9, 1)
        except OSError:
            pass
        temps = self.temperatures()
        if temps:
            out["temperatures_c"] = temps
            out["temp_max_c"] = max(temps.values())
        # Metrics' own cost, so it can be seen not to weigh on the hub
        try:
            ticks, hz = self._self_ticks(), os.sysconf("SC_CLK_TCK")
            if self.prev_self:
                dticks, dtime = ticks - self.prev_self[0], now_mono - self.prev_self[1]
                out["metrics_app_cpu_pct"] = round(100 * dticks / hz / dtime, 2) if dtime > 0 else None
            self.prev_self = (ticks, now_mono)
            for line in (self.proc / "self" / "status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    out["metrics_app_memory_mb"] = round(int(line.split()[1]) / 1024, 1)
        except (OSError, ValueError, IndexError):
            pass
        return out


def hub_words(hw: dict) -> str:
    if not isinstance(hw, dict) or "_unavailable" in hw:
        return "Hub hardware not readable."
    bits = []
    if hw.get("cpu_pct") is not None:
        bits.append(f"processor {hw['cpu_pct']:g}%")
    if hw.get("memory_used_pct") is not None:
        bits.append(f"memory {hw['memory_used_pct']:g}% ({hw['memory_used_mb'] / 1024:.1f} of {hw['memory_total_mb'] / 1024:.1f} GB)")
    if hw.get("temp_max_c") is not None:
        bits.append(f"hottest sensor {hw['temp_max_c']:g} °C")
    if hw.get("disk_used_pct") is not None:
        bits.append(f"disk {hw['disk_used_pct']:g}% used")
    text = "Hub: " + ", ".join(bits) + "." if bits else "Hub: no readings yet."
    if hw.get("metrics_app_cpu_pct") is not None:
        text += f" Metrics itself: {hw['metrics_app_cpu_pct']:g}% processor, {hw.get('metrics_app_memory_mb', '?')} MB."
    return text


CSV_FIELDS = ["time", "cpu_pct", "memory_used_pct", "memory_used_mb", "swap_used_mb", "load_1m", "temp_max_c",
              "disk_used_pct", "metrics_app_cpu_pct", "metrics_app_memory_mb"]


def csv_line(when: datetime, hw: dict) -> str:
    vals = [when.strftime("%Y-%m-%dT%H:%M:%SZ")] + ["" if hw.get(f) is None else str(hw.get(f)) for f in CSV_FIELDS[1:]]
    return ",".join(vals) + "\n"


class Hub:
    """Read-only access to Home Assistant and the Supervisor with the app's own token."""

    def __init__(self, session, token, core_url, ws_url, supervisor_url):
        self.session, self.token = session, token
        self.core_url, self.ws_url, self.supervisor_url = core_url.rstrip("/"), ws_url, supervisor_url.rstrip("/")
        self.ws = None
        self.msg_id = 0

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.token}"}

    async def get(self, url):
        async with self.session.get(url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status != 200:
                return {"_unavailable": f"HTTP {r.status}"}
            return await r.json()

    async def connect(self):
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=30)
        hello = await self.ws.receive_json(timeout=10)
        if hello.get("type") != "auth_required":
            raise ConnectionError(f"unexpected greeting {hello.get('type')}")
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        ok = await self.ws.receive_json(timeout=10)
        if ok.get("type") != "auth_ok":
            raise ConnectionError("Home Assistant refused the app's token")

    async def command(self, ctype, **fields):
        if ctype not in READ_COMMANDS:
            raise PermissionError(f"{ctype} is not a read command")
        if self.ws is None or self.ws.closed:
            await self.connect()
        self.msg_id += 1
        try:
            await self.ws.send_json({"id": self.msg_id, "type": ctype, **fields})
            while True:
                msg = await self.ws.receive_json(timeout=20)
                if msg.get("id") == self.msg_id and msg.get("type") == "result":
                    if not msg.get("success"):
                        raise RuntimeError(f"{ctype}: {(msg.get('error') or {}).get('message')}")
                    return msg.get("result")
        except (aiohttp.ClientError, ConnectionError, asyncio.TimeoutError, TypeError):
            await self.close()   # a dropped connection is reopened on the next command
            raise

    async def close(self):
        ws, self.ws = self.ws, None
        if ws is not None and not ws.closed:
            try:
                await ws.close()
            except Exception:
                pass


class Reporter:
    def __init__(self, hub: Hub, out_dir: Path, data_dir: Path, keep_days: int):
        self.hub, self.out_dir, self.data_dir, self.keep_days = hub, out_dir, data_dir, keep_days
        self.seen_file = data_dir / "seen_runs.json"
        self.runs_file = data_dir / "runs.jsonl"
        try:
            self.seen = json.loads(self.seen_file.read_text())
        except (OSError, ValueError):
            self.seen = []
        self.out_warned = False
        self.hardware = HubHardware(os.environ.get("PROC_ROOT", "/proc"), os.environ.get("SYS_ROOT", "/sys"),
                                    str(data_dir))

    async def collect_runs(self) -> list:
        new = []
        listing = await self.hub.command("assist_pipeline/pipeline/list")
        for pipe in listing.get("pipelines", []):
            runs = await self.hub.command("assist_pipeline/pipeline_debug/list", pipeline_id=pipe["id"])
            for run in runs.get("pipeline_runs", []):
                rid = run["pipeline_run_id"]
                if rid in self.seen:
                    continue
                detail = await self.hub.command("assist_pipeline/pipeline_debug/get",
                                                pipeline_id=pipe["id"], pipeline_run_id=rid)
                events = detail.get("events", [])
                if not any(e.get("type") in ("run-end", "error") for e in events):
                    continue  # still running; read it next time
                new.append(summarize_run(pipe.get("name", pipe["id"]), rid, events))
                self.seen.append(rid)
        self.seen = self.seen[-500:]
        self.seen_file.write_text(json.dumps(self.seen))
        if new:
            with self.runs_file.open("a") as f:
                for r in sorted(new, key=lambda r: r.get("started") or ""):
                    f.write(json.dumps(r) + "\n")
        return new

    def all_runs(self) -> list:
        try:
            return [json.loads(line) for line in self.runs_file.read_text().splitlines() if line.strip()]
        except OSError:
            return []

    def received_through(self) -> str:
        """Last day the Mac confirmed it pulled in full (marker /share/.received/<folder>.txt); "" if none."""
        try:
            text = (self.out_dir.parent / ".received" / f"{self.out_dir.name}.txt").read_text().strip()
        except OSError:
            return ""
        return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""

    def prune(self, now):
        runs = self.all_runs()
        received = self.received_through()

        def keep(r):
            s = parse_ts(r.get("started"))
            if not s:
                return False
            age = now - s
            if age <= timedelta(days=self.keep_days):
                return True
            # older than keep_days: dropped only after the Mac confirmed that day, or at the hard limit (3 x)
            return age <= timedelta(days=self.keep_days * 3) and f"{s:%Y-%m-%d}" > received
        kept = [r for r in runs if keep(r)]
        if len(kept) != len(runs):
            self.runs_file.write_text("".join(json.dumps(r) + "\n" for r in kept))

    async def errors(self) -> list:
        entries = await self.hub.command("system_log/list")
        out = []
        for e in entries or []:
            if e.get("level") not in ("WARNING", "ERROR", "CRITICAL"):
                continue
            ts = e.get("timestamp")
            out.append({"level": e.get("level"), "source": e.get("name"),
                        "message": " | ".join(e.get("message") or [])[:300], "count": e.get("count"),
                        "last": datetime.fromtimestamp(ts, timezone.utc).isoformat() if isinstance(ts, (int, float)) else ts})
        return sorted(out, key=lambda e: str(e.get("last")), reverse=True)[:50]

    async def devices(self) -> dict:
        states = await self.hub.get(f"{self.hub.core_url}/states")
        if isinstance(states, dict):
            return {"_unavailable": states.get("_unavailable")}
        items, unavailable = [], []
        for s in states:
            domain = s["entity_id"].split(".", 1)[0]
            if domain not in DOMAINS:
                continue
            attrs = s.get("attributes") or {}
            item = {"entity": s["entity_id"], "name": attrs.get("friendly_name"), "state": s.get("state"),
                    "unit": attrs.get("unit_of_measurement"), "since": s.get("last_changed")}
            if domain == "update":
                item.update(installed=attrs.get("installed_version"), latest=attrs.get("latest_version"))
            items.append(item)
            if s.get("state") in ("unavailable", "unknown"):
                unavailable.append(s["entity_id"])
        return {"count": len(items), "unavailable": unavailable, "entities": items}

    async def by_device(self, states_view: dict) -> list:
        """Every physical device with its health in one place: online or not, signal, and its readings."""
        devices = await self.hub.command("config/device_registry/list")
        entities = await self.hub.command("config/entity_registry/list")
        areas = {a["area_id"]: a.get("name") for a in (await self.hub.command("config/area_registry/list") or [])}
        state_of = {e["entity"]: e for e in states_view.get("entities", [])}
        by_dev = {}
        for ent in entities or []:
            if ent.get("device_id") and ent["entity_id"] in state_of:
                by_dev.setdefault(ent["device_id"], []).append(state_of[ent["entity_id"]])
        out = []
        for d in devices or []:
            if d.get("entry_type") == "service" or d["id"] not in by_dev:
                continue
            items = by_dev[d["id"]]
            readings = [i for i in items if i["entity"].split(".")[0] != "update"]
            if not readings:
                continue
            signal = next((i["state"] for i in readings if "signal" in i["entity"] or "rssi" in i["entity"]), None)
            offline = all(i["state"] in ("unavailable", "unknown") for i in readings)
            out.append({"device": d.get("name_by_user") or d.get("name"), "maker": d.get("manufacturer"),
                        "model": d.get("model"), "area": areas.get(d.get("area_id")),
                        "online": not offline, "signal": signal,
                        "readings": {i["entity"]: (i["state"], i.get("unit")) for i in readings}})
        return sorted(out, key=lambda x: (x["online"], str(x["area"]), str(x["device"])))

    async def system(self) -> dict:
        sup = self.hub.supervisor_url
        out = {}
        for key, path in (("core", "/core/info"), ("os", "/os/info")):   # app list and stats need a higher role
            try:
                res = await self.hub.get(f"{sup}{path}")
            except Exception as e:  # one unreachable endpoint shouldn't sink the report
                res = {"_unavailable": str(e)}
            data = res.get("data", res) if isinstance(res, dict) else res
            if key == "core" and isinstance(data, dict) and "_unavailable" not in data:
                data = {"version": data.get("version"), "update": data.get("version_latest")}
            elif key == "os" and isinstance(data, dict) and "_unavailable" not in data:
                data = {"version": data.get("version"), "update": data.get("version_latest"), "board": data.get("board")}
            elif key == "apps" and isinstance(data, dict) and "addons" in data:
                data = [{"name": a.get("name"), "slug": a.get("slug"), "version": a.get("version"),
                         "state": a.get("state"), "update_available": a.get("update_available")}
                        for a in data["addons"]]
            elif key == "hub_load" and isinstance(data, dict) and "_unavailable" not in data:
                data = {"cpu_pct": data.get("cpu_percent"), "memory_pct": data.get("memory_percent")}
            out[key] = data
        return out

    def check_folder(self, share_root: Path):
        """Warns once if the report folder sits on the hub's own disk rather than a mounted network folder."""
        try:
            top = share_root / self.out_dir.relative_to(share_root).parts[0]
        except (ValueError, IndexError):
            return
        if top.exists() and not os.path.ismount(top):
            log.warning("%s is not a mounted network folder, so the report stays on the hub. Add it under "
                        "Settings > System > Storage (usage: Share) or change the folder option.", top)
        elif not top.exists():
            log.warning("%s doesn't exist: no network folder with that name is mounted. Add it under "
                        "Settings > System > Storage (usage: Share) or change the folder option.", top)

    def log_hardware(self, now: datetime, hw: dict):
        """One line a minute in a file per day (hardware-YYYY-MM-DD.csv); files older than keep_days are removed."""
        if not isinstance(hw, dict) or "_unavailable" in hw:
            return
        name = f"hardware-{now:%Y-%m-%d}.csv"
        day = self.data_dir / name
        if not day.exists():
            day.write_text(",".join(CSV_FIELDS) + "\n")
        with day.open("a") as f:
            f.write(csv_line(now, hw))
        self.write(name, day.read_text())
        cutoff = f"hardware-{now - timedelta(days=self.keep_days):%Y-%m-%d}.csv"
        hard = f"hardware-{now - timedelta(days=self.keep_days * 3):%Y-%m-%d}.csv"
        received = f"hardware-{self.received_through() or '0000-00-00'}.csv"
        for folder in (self.data_dir, self.out_dir):
            try:
                for old in folder.glob("hardware-*.csv"):
                    if old.name < cutoff and (old.name <= received or old.name < hard):
                        old.unlink()
            except OSError:
                pass

    def write(self, name: str, text: str):
        """Writes to the app's own folder, then to the shared folder if it's reachable (the Mac may be off)."""
        (self.data_dir / name).write_text(text)
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.out_dir / f".{name}.tmp"
            tmp.write_text(text)
            tmp.replace(self.out_dir / name)
            self.out_warned = False
        except OSError as e:
            if not self.out_warned:
                log.warning("Shared folder %s not writable (%s); keeping the report in the app's own folder",
                            self.out_dir, e)
                self.out_warned = True

    async def cycle(self):
        now = datetime.now(timezone.utc)
        report = {"written": now.isoformat(), "read_only": True}
        sections = {"new_runs": self.collect_runs, "errors": self.errors,
                    "devices": self.devices, "system": self.system}
        for name, fn in sections.items():
            try:
                report[name] = await fn()
            except Exception as e:
                log.warning("Couldn't read %s: %s", name, e)
                report[name] = {"_unavailable": str(e)}
        try:
            report["hub_hardware"] = self.hardware.read()
        except Exception as e:
            report["hub_hardware"] = {"_unavailable": str(e)}
        if isinstance(report.get("devices"), dict) and "entities" in report["devices"]:
            try:
                report["by_device"] = await self.by_device(report["devices"])
            except Exception as e:
                log.warning("Couldn't group devices: %s", e)
                report["by_device"] = {"_unavailable": str(e)}
        await self.hub.close()   # one short connection per cycle; nothing held open between reads
        self.log_hardware(now, report["hub_hardware"])
        report["hub_in_words"] = hub_words(report["hub_hardware"])
        new_runs = report.pop("new_runs")
        self.prune(now)
        runs = self.all_runs()
        report["last_24h"] = day_figures(runs, now)
        report["recent_runs"] = runs[-20:]
        self.write("report.json", json.dumps(report, indent=1))
        self.write("runs.jsonl", "".join(json.dumps(r) + "\n" for r in runs))
        if isinstance(new_runs, list) and new_runs:
            log.info("%d new Assist run(s) recorded", len(new_runs))
        return report


async def run(reporter: Reporter, interval: int):
    while True:
        started = time.monotonic()
        try:
            await reporter.cycle()
        except Exception as e:
            log.warning("Report cycle failed: %s", e)
        await asyncio.sleep(max(5, interval - (time.monotonic() - started)))


HUB_FOLDER = "metrics-hub"
FILE_DAY = re.compile(r"^hardware-\d{4}-\d{2}-\d{2}\.csv$")


def resolve_folder(setting: str) -> str:
    """Folder under /share. A setting inside the Mac share (macshare/...) is the old default: use the hub folder."""
    name = (setting or "").strip().strip("/")
    if not name or name.split("/")[0] == "macshare":
        return HUB_FOLDER
    return name


def make_app(data_dir: Path) -> web.Application:
    """Read-only HTTP view of the latest data, for other software on the hub (http://<app host>:8099/...)
    and for Home Assistant's ingress page: report.json, runs.jsonl, hardware-YYYY-MM-DD.csv, and a list."""
    def read(name: str) -> web.Response:
        path = data_dir / name
        if not path.is_file():
            raise web.HTTPNotFound(text="not written yet")
        return web.Response(body=path.read_bytes(), content_type="application/json" if name.endswith(".json") else "text/plain",
                            charset="utf-8")

    async def index(request):
        files = ["report.json", "runs.jsonl"] + sorted(p.name for p in data_dir.glob("hardware-*.csv") if FILE_DAY.match(p.name))
        return web.Response(text="Metrics (read-only, kept on the hub)\n" + "".join(f"{n}\n" for n in files))

    async def report(request):
        return read("report.json")

    async def runs(request):
        return read("runs.jsonl")

    async def hardware(request):
        name = request.match_info["name"]
        if not FILE_DAY.match(name):
            raise web.HTTPNotFound(text="no such file")
        return read(name)

    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/report.json", report), web.get("/runs.jsonl", runs),
                    web.get("/{name}", hardware)])
    return app


async def amain():
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    out_dir = Path(os.environ.get("SHARE_ROOT", "/share")) / resolve_folder(os.environ.get("REPORT_FOLDER", HUB_FOLDER))
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    runner = web.AppRunner(make_app(data_dir))
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("INGRESS_PORT", "8099"))).start()
    interval = int(os.environ.get("REPORT_INTERVAL") or 60)
    keep_days = int(os.environ.get("REPORT_KEEP_DAYS") or 30)
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, token,
                  os.environ.get("HA_URL", "http://supervisor/core/api"),
                  os.environ.get("HA_WS", "ws://supervisor/core/websocket"),
                  os.environ.get("SUPERVISOR_URL", "http://supervisor"))
        log.info("Writing metrics to %s every %d s (read-only)", out_dir, interval)
        reporter = Reporter(hub, out_dir, data_dir, keep_days)
        await run(reporter, interval)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())


if __name__ == "__main__":
    main()
