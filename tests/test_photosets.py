"""Photo lists with a 'when': most specific active list wins. Run from the repo root: python3 tests/test_photosets.py"""
import sys, importlib.util, datetime
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("ss", "screensaver/screensaver.py"); ss = importlib.util.module_from_spec(spec); spec.loader.exec_module(ss)

class L:
    def __init__(self, cid, ids): self.collection, self.photos = cid, [{"id": i} for i in ids]
    def public(self): return {"settings": {"seconds": 60}, "photos": [dict(p, src="x", name="n") for p in self.photos]}
    def status(self): return {"photos": len(self.photos), "error": None}
class N:
    tz = "UTC"
    def __init__(self, v): self.v = v
    def level(self): return self.v
def at(y, mo, d, h): return datetime.datetime(y, mo, d, h, tzinfo=datetime.timezone.utc).timestamp()
def ids(sets, lv, t):
    sets.now = lambda: t; return sorted(p["id"] for p in sets.public(lv)["photos"])

E = [(L("any", ["a1"]), "always"), (L("nt", ["n1"]), "night"), (L("dy", ["d1"]), "day"), (L("xm", ["x1"]), "12-01..12-26"), (L("xn", ["xn1"]), "night 12-01..12-26"), (L("ny", ["y1"]), "12-30..01-02")]
S = ss.PhotoSets(E, N(0))
assert ids(S, 0.0, at(2026, 6, 10, 12)) == ["d1"], "day in june: the day list"
assert ids(S, 1.0, at(2026, 6, 10, 23)) == ["n1"], "night in june: the night list"
assert ids(S, 0.0, at(2026, 12, 10, 12)) == ["x1"], "december day: the holiday list"
assert ids(S, 1.0, at(2026, 12, 10, 22)) == ["xn1"], "december night: the holiday-night list"
assert ids(S, 0.0, at(2027, 1, 1, 12)) == ["y1"], "new year range wraps"
S2 = ss.PhotoSets([(L("h", ["h1"]), "06-11"), (L("e", ["e1"]), "17-22")], N(0))
assert ids(S2, 0, at(2026, 6, 10, 8)) == ["h1"] and ids(S2, 0, at(2026, 6, 10, 18)) == ["e1"]
assert sorted(ids(S2, 0, at(2026, 6, 10, 14))) == ["e1", "h1"], "nothing active: every list"
S3 = ss.PhotoSets([(L("a", ["p"]), "always"), (L("b", ["p", "q"]), "always")], N(0))
assert ids(S3, 0, at(2026, 6, 10, 8)) == ["p", "q"], "duplicate photos once"
assert ss.PhotoSets([(L("z", ["z"]), "sometime")]).warnings, "unknown word is reported"
assert ss.PhotoSets([(L("e", []), "night")]).active(1.0) == []
assert ss.advent_start(2026) == (11, 29) and ss.advent_start(2027) == (11, 28) and ss.advent_start(2028) == (12, 3), "advent 2026/27/28"
C = ss.PhotoSets([(L("g", ["g1"]), "day"), (L("xd", ["xd1"]), "christmas day"), (L("xn", ["xn1"]), "christmas night")], N(0))
assert ids(C, 0.0, at(2026, 11, 28, 12)) == ["g1"], "the day before Advent"
assert ids(C, 0.0, at(2026, 11, 29, 12)) == ["xd1"], "Advent Sunday 2026"
assert ids(C, 1.0, at(2026, 12, 30, 22)) == ["xn1"], "30 Dec night"
assert ids(C, 0.0, at(2027, 1, 1, 12)) == ["g1"], "1 Jan is over"
print("photosets: all tests passed")
