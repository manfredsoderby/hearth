"""Metrics 0.2: hub hardware from the kernel's counters, the daily CSV, and devices grouped with their health.
Run: python tests/test_metrics_hardware.py"""
import asyncio, json, sys, tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, "metrics")
import metrics as m

checks = []
def check(name, ok): checks.append(ok); print(("ok  " if ok else "FAIL"), name)

def fake_roots(tmp: Path, busy: int, idle: int, self_ticks: int):
    proc, sysr = tmp / "proc", tmp / "sys"
    (proc / "self").mkdir(parents=True, exist_ok=True)
    (proc / "stat").write_text(f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\ncpu0 1 0 0 1\ncpu1 1 0 0 1\ncpu2 1 0 0 1\ncpu3 1 0 0 1\nintr 5\n")
    (proc / "meminfo").write_text("MemTotal:       16000000 kB\nMemFree:  1000000 kB\nMemAvailable:   12000000 kB\nSwapTotal: 1000 kB\nSwapFree: 1000 kB\n")
    (proc / "loadavg").write_text("0.52 0.40 0.31 1/300 1234\n")
    (proc / "uptime").write_text("90000.5 300000.0\n")
    (proc / "self" / "stat").write_text("42 (python (x)) S " + " ".join(["0"] * 10) + f" {self_ticks} 0 " + " ".join(["0"] * 30))
    (proc / "self" / "status").write_text("Name: python\nVmRSS:   25600 kB\n")
    z = sysr / "class" / "thermal" / "thermal_zone0"; z.mkdir(parents=True, exist_ok=True)
    (z / "type").write_text("x86_pkg_temp\n"); (z / "temp").write_text("52000\n")
    h = sysr / "class" / "hwmon" / "hwmon1"; h.mkdir(parents=True, exist_ok=True)
    (h / "name").write_text("coretemp\n"); (h / "temp2_input").write_text("55000\n"); (h / "temp2_label").write_text("Core 0\n")
    return proc, sysr

with tempfile.TemporaryDirectory() as t:
    tmp = Path(t)
    proc, sysr = fake_roots(tmp, busy=1000, idle=9000, self_ticks=100)
    hw = m.HubHardware(proc, sysr, t)
    first = hw.read(now_mono=0.0)
    check("first reading has no processor % yet (needs two)", first["cpu_pct"] is None)
    fake_roots(tmp, busy=1100, idle=9900, self_ticks=106)       # +100 busy of +1000 total
    second = hw.read(now_mono=60.0)
    check("processor 10% between readings", second["cpu_pct"] == 10.0)
    check("4 cores counted", second["cores"] == 4)
    check("memory 25% used (12 of 16 GB free)", second["memory_used_pct"] == 25.0)
    check("load and uptime", second["load_1m"] == 0.52 and second["uptime_h"] == 25.0)
    check("temperatures from thermal zone and hwmon, hottest 55 °C",
          second["temperatures_c"] == {"x86_pkg_temp": 52.0, "coretemp Core 0": 55.0} and second["temp_max_c"] == 55.0)
    hz = __import__("os").sysconf("SC_CLK_TCK")
    check("Metrics' own processor use from its ticks", second["metrics_app_cpu_pct"] == round(100 * 6 / hz / 60, 2))
    check("Metrics' own memory 25 MB", second["metrics_app_memory_mb"] == 25.0)
    check("disk reading present", "disk_used_pct" in second)
    words = m.hub_words(second)
    check("plain words", words.startswith("Hub: processor 10%, memory 25%") and "Metrics itself" in words)
    # missing files don't crash
    empty = m.HubHardware(tmp / "nope", tmp / "nope", t).read()
    check("missing counters reported, no crash", "cpu_error" in empty and "memory_error" in empty)

    # daily CSV and pruning
    out, data = tmp / "share" / "metrics", tmp / "data"; data.mkdir()
    rep = m.Reporter(None, out, data, keep_days=2)
    now = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)
    (data / "hardware-2026-11-20.csv").write_text("old\n")
    rep.log_hardware(now, second); rep.log_hardware(now + timedelta(minutes=1), second)
    lines = (out / "hardware-2026-11-30.csv").read_text().splitlines()
    check("CSV: header plus one line a minute, copied to the shared folder",
          lines[0].startswith("time,cpu_pct") and len(lines) == 3 and lines[1].startswith("2026-11-30T02:00:00Z,10.0,25.0"))
    check("old daily files removed (past the hard limit)", not (data / "hardware-2026-11-20.csv").exists())
    # Receipt rule: files older than keep_days go only after the Mac confirmed that day.
    (data / "hardware-2026-11-26.csv").write_text("a\n"); (data / "hardware-2026-11-28.csv").write_text("b\n")
    rep.log_hardware(now + timedelta(minutes=2), second)
    check("unconfirmed old day kept (4 days old, keep 2)", (data / "hardware-2026-11-26.csv").exists())
    (tmp / "share" / ".received").mkdir()
    (tmp / "share" / ".received" / "metrics.txt").write_text("2026-11-27\n")
    rep.log_hardware(now + timedelta(minutes=3), second)
    check("confirmed old day deleted", not (data / "hardware-2026-11-26.csv").exists())
    check("day inside keep_days kept", (data / "hardware-2026-11-28.csv").exists())

# devices grouped
class StubHub:
    async def command(self, ctype, **kw):
        assert ctype in m.READ_COMMANDS
        return {"config/device_registry/list": [
                    {"id": "d1", "name": "Air purifier", "manufacturer": "Philips", "model": "AC0950/10", "area_id": "living"},
                    {"id": "d2", "name": "Corridor", "manufacturer": "WiZ", "model": "E14", "area_id": "corridor"},
                    {"id": "d3", "name": "Backup", "entry_type": "service"}],
                "config/entity_registry/list": [
                    {"entity_id": "sensor.air_purifier_pm2_5", "device_id": "d1"},
                    {"entity_id": "sensor.air_purifier_signal_strength", "device_id": "d1"},
                    {"entity_id": "update.philips_purifier_update", "device_id": "d1"},
                    {"entity_id": "light.corridor", "device_id": "d2"},
                    {"entity_id": "sensor.backup_state", "device_id": "d3"}],
                "config/area_registry/list": [{"area_id": "living", "name": "Living Room"}, {"area_id": "corridor", "name": "Corridor"}]}[ctype]

view = {"entities": [{"entity": "sensor.air_purifier_pm2_5", "state": "9", "unit": "µg/m³"},
                     {"entity": "sensor.air_purifier_signal_strength", "state": "-45", "unit": "dBm"},
                     {"entity": "update.philips_purifier_update", "state": "off", "unit": None},
                     {"entity": "light.corridor", "state": "unavailable", "unit": None},
                     {"entity": "sensor.backup_state", "state": "idle", "unit": None}]}
rep = m.Reporter.__new__(m.Reporter); rep.hub = StubHub()
grouped = asyncio.run(rep.by_device(view))
check("offline devices listed first", grouped[0]["device"] == "Corridor" and grouped[0]["online"] is False)
pur = grouped[1]
check("purifier grouped: area, signal, readings; update entity left out",
      pur["area"] == "Living Room" and pur["signal"] == "-45" and set(pur["readings"]) == {"sensor.air_purifier_pm2_5", "sensor.air_purifier_signal_strength"})
check("service entries (backup) left out", all(g["device"] != "Backup" for g in grouped))

print(f"\n{sum(checks)}/{len(checks)} passed"); sys.exit(0 if all(checks) else 1)
