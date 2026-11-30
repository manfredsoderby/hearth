"""Purifier bridge 0.1.2: a dropped status stream is reopened quietly; offline only if reopening fails.
Needs a broker on localhost:1883. Run: python tests/test_purifier_reconnect.py"""
import asyncio, json, sys
sys.path.insert(0, "purifier")
import purifier
import aiomqtt

STATUS = {"D01S03": "Living room", "D01S05": "AC0950/10", "D01S0D": "688001001366", "D01S12": "0.3.3",
          "D03102": 1, "D0310C": 0, "D0310D": 1, "D03221": 1, "D03120": 1, "D0540E": 8665, "D05408": 9600,
          "D0520D": 0, "D05207": 720, "D03103": 0, "D03130": 100, "D01102": 0, "D01107": 0, "rssi": -43}

class Flaky:
    """Each stream yields one status, then fails like an unanswered renewal (TimeoutError with no message).
    create() fails while `refuse` is set."""
    streams = 0
    refuse = False

    @classmethod
    async def create(cls, host, port=5683, **kw):
        if cls.refuse:
            raise OSError("host unreachable")
        return cls()

    async def observe_status(self, **kw):
        Flaky.streams += 1
        yield dict(STATUS)
        await asyncio.sleep(0.2)
        raise TimeoutError()

    async def set_control_values(self, data, **kw): return True
    async def shutdown(self): pass


class Silent(Flaky):
    """The purifier never answers the first status request."""
    async def observe_status(self, **kw):
        Flaky.streams += 1
        await asyncio.sleep(3600)
        yield dict(STATUS)

purifier.Client = Flaky

async def main():
    checks = {}
    cfg = {"hostname": "127.0.0.1", "port": 1883, "identifier": "bridge-reconnect-test"}
    topic = "home/reconnect_room/purifier/availability"
    seen = []
    async with aiomqtt.Client("127.0.0.1", 1883, identifier="observer-reconnect") as obs:
        await obs.publish(topic, b"", retain=True)          # clear any retained value
        await obs.subscribe(topic)

        async def collect(seconds):
            try:
                async with asyncio.timeout(seconds):
                    async for m in obs.messages:
                        if m.payload:
                            seen.append(m.payload.decode())
            except TimeoutError:
                pass

        bridge = asyncio.create_task(purifier.Bridge("192.0.2.1", "reconnect_room", cfg).run())
        await collect(4)   # several drop-and-reconnect cycles
        checks["stream dropped and reopened several times"] = Flaky.streams >= 3
        checks["online announced once"] = seen.count("online") == 1
        checks["never offline during quiet reconnects"] = "offline" not in seen

        Flaky.refuse = True   # now reconnecting fails
        await collect(3)
        checks["offline when reconnecting fails"] = seen[-1:] == ["offline"]

        Flaky.refuse = False  # purifier back
        await collect(8)
        checks["online again when it comes back"] = seen[-1:] == ["online"]
        bridge.cancel()

        # a purifier that never answers the first request: the bridge must give up and retry, not hang
        purifier.FIRST_STATUS_TIMEOUT = 0.5
        purifier.Client = Silent
        before = Flaky.streams
        bridge = asyncio.create_task(purifier.Bridge("192.0.2.1", "reconnect_room", cfg).run())
        await collect(4)
        checks["unanswered first request is retried, not hung"] = Flaky.streams - before >= 2
        bridge.cancel()
        await obs.publish(topic, b"", retain=True)
    for k, v in checks.items():
        print("ok  " if v else "FAIL", k)
    print(f"{sum(checks.values())}/{len(checks)} passed")
    sys.exit(0 if all(checks.values()) else 1)

asyncio.run(main())
