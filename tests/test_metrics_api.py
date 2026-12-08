"""Metrics read API and folder setting: other software on the hub can fetch the latest data; nothing leaves the hub.
Run: python tests/test_metrics_api.py"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "metrics"))
import metrics as m  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


async def main():
    data = Path(tempfile.mkdtemp())
    async with TestClient(TestServer(m.make_app(data))) as c:
        r = await c.get("/report.json")
        check("nothing written yet: 404, no crash", r.status == 404)
        (data / "report.json").write_text(json.dumps({"written": "now", "last_24h": {"runs": 3}}))
        (data / "runs.jsonl").write_text('{"stt": 0.5}\n{"stt": 0.6}\n')
        (data / "hardware-2026-12-08.csv").write_text("time,cpu\n12:00,3\n")
        (data / "seen_runs.json").write_text("[]")
        r = await c.get("/report.json")
        check("report.json served as JSON", r.status == 200 and "json" in r.content_type and (await r.json())["last_24h"]["runs"] == 3)
        r = await c.get("/runs.jsonl")
        check("runs.jsonl served, one line per run", r.status == 200 and len((await r.text()).splitlines()) == 2)
        r = await c.get("/hardware-2026-12-08.csv")
        check("a hardware day is served", r.status == 200 and "cpu" in await r.text())
        r = await c.get("/seen_runs.json")
        check("other files in the data folder are not served", r.status == 404)
        r = await c.get("/..%2Fetc%2Fpasswd")
        check("path tricks are refused", r.status == 404)
        r = await c.get("/")
        txt = await r.text()
        check("index lists the files", r.status == 200 and "report.json" in txt and "hardware-2026-12-08.csv" in txt and "seen_runs" not in txt)
    check("folder: old Mac setting -> hub folder", m.resolve_folder("macshare/metrics") == "metrics-hub")
    check("folder: empty -> hub folder", m.resolve_folder("") == "metrics-hub")
    check("folder: hub setting kept", m.resolve_folder("metrics-hub") == "metrics-hub")


asyncio.run(main())
print(f"\n{'all passed' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
