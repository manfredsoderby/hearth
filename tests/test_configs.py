"""Every app's config.yaml must parse and carry the fields Home Assistant needs. Run: python tests/test_configs.py"""
import sys
from pathlib import Path
import yaml

bad = 0
for cfg in sorted(Path(".").glob("*/config.yaml")):
    try:
        data = yaml.safe_load(cfg.read_text())
        missing = [k for k in ("name", "version", "slug", "description", "arch") if k not in data]
        ok = not missing and isinstance(data["version"], str)
        print(("ok  " if ok else "FAIL"), cfg, f"missing {missing}" if missing else "")
    except yaml.YAMLError as e:
        ok = False
        print("FAIL", cfg, str(e).splitlines()[0])
    bad += not ok
print(f"\n{'all configs valid' if not bad else f'{bad} invalid'}")
sys.exit(1 if bad else 0)
