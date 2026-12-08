"""SearXNG app launcher: settings come out right. Run: python tests/test_searxng.py"""
import json, os, sys, tempfile
sys.path.insert(0, "searxng")
import launcher, yaml

s = launcher.build_settings({"engines": ["wikipedia", "bing news"], "request_timeout": 2.5, "max_request_timeout": 1.0}, "k")
assert s["outgoing"]["max_request_timeout"] == 2.5, "max timeout never below one-engine timeout"
y = yaml.safe_load(launcher.to_yaml(s))
assert y["use_default_settings"]["engines"]["keep_only"] == ["wikipedia", "bing news"]
assert y["search"]["formats"] == ["html", "json"] and y["server"]["limiter"] is False
assert launcher.build_settings({}, "k")["use_default_settings"] is True, "no engines listed = defaults"
assert s["general"]["contact_url"].startswith("https://"), "wikipedia needs a contact url"
with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "secret")
    a = launcher.secret(p); b = launcher.secret(p)
    assert a == b and len(a) >= 32, "secret made once, then reused"
    assert launcher.read_options(os.path.join(d, "missing.json")) == {}
assert all(e["disabled"] is False for e in s["engines"]) and [e["name"] for e in s["engines"]] == ["wikipedia", "bing news"]
print("searxng launcher tests passed")
