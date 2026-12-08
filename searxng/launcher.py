"""Writes SearXNG's settings.yml from the app options (/data/options.json), then starts the official entrypoint."""
import json
import os
import secrets
import sys

OPTIONS = os.environ.get("SEARXNG_OPTIONS", "/data/options.json")
SECRET_FILE = os.environ.get("SEARXNG_SECRET_FILE", "/data/secret_key")
ENTRYPOINT = "/usr/local/searxng/entrypoint.sh"


def read_options(path=OPTIONS):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def secret(path=SECRET_FILE):
    try:
        with open(path) as f:
            value = f.read().strip()
        if value:
            return value
    except OSError:
        pass
    value = secrets.token_hex(24)
    try:
        with open(path, "w") as f:
            f.write(value)
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value


def build_settings(opts, key):
    engines = [e for e in opts.get("engines", []) if isinstance(e, str) and e.strip()]
    timeout = float(opts.get("request_timeout", 2.5))
    max_timeout = max(float(opts.get("max_request_timeout", 4.0)), timeout)
    settings = {
        "use_default_settings": {"engines": {"keep_only": engines}} if engines else True,
        "general": {"instance_name": "Allegra lookup", "debug": False, "enable_metrics": False,
                    "contact_url": opts.get("contact_url") or "https://github.com/manfredsoderby/hearth"},
        "search": {"safe_search": 0, "autocomplete": "", "default_lang": "en", "formats": ["html", "json"]},
        "server": {"secret_key": key, "limiter": False, "public_instance": False, "image_proxy": False},
        "outgoing": {"request_timeout": timeout, "max_request_timeout": max_timeout},
    }
    if engines:
        # keep_only keeps an engine but not its default "disabled" flag: switch each kept engine on.
        settings["engines"] = [{"name": e, "disabled": False} for e in engines]
    return settings


def to_yaml(obj, indent=0):
    """Small JSON-style writer (YAML reads JSON), so no extra library is needed in the image."""
    return json.dumps(obj, indent=2)


def main():
    opts = read_options()
    settings = build_settings(opts, secret())
    config_dir = os.environ.get("__SEARXNG_CONFIG_PATH", "/etc/searxng")
    os.makedirs(config_dir, exist_ok=True)
    with open(os.path.join(config_dir, "settings.yml"), "w") as f:
        f.write(to_yaml(settings))
    os.environ["GRANIAN_WORKERS"] = str(int(opts.get("workers", 1)))
    os.execv(ENTRYPOINT, [ENTRYPOINT])


if __name__ == "__main__":
    sys.exit(main())
