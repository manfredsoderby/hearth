"""Fetch the model once, then run llama.cpp's server for it. The server is only reachable from inside the hub."""
import json
import os
import shutil
import urllib.request
from pathlib import Path

REPO = "unsloth/Qwen4-35B-A3B-GGUF"
FOLDER = "UD-IQ2_XXS"
FILES = [f"Qwen4-35B-A3B-UD-IQ2_XXS-0000{i}-of-00002.gguf" for i in (1, 2)]
MODELS = Path("/data/models")


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "local-brain"}), timeout=60)


def download(name):
    sizes = {f["path"]: f["size"] for f in json.load(fetch(f"https://huggingface.co/api/models/{REPO}/tree/main/{FOLDER}"))}
    size, target = sizes[f"{FOLDER}/{name}"], MODELS / name
    if target.exists() and target.stat().st_size == size:
        return
    MODELS.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(MODELS).free < size + 5e9:
        raise SystemExit("not enough free disk")
    print(f"downloading {name} ({size / 1e9:.1f} GB)", flush=True)
    part = target.with_suffix(".part")
    with fetch(f"https://huggingface.co/{REPO}/resolve/main/{FOLDER}/{name}") as r, part.open("wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    if part.stat().st_size != size:
        raise SystemExit("download is incomplete")
    part.rename(target)


if __name__ == "__main__":
    for name in FILES:
        download(name)
    print("starting the model", flush=True)
    os.execvp("llama-server", [
        "llama-server", "-m", str(MODELS / FILES[0]), "--host", "0.0.0.0", "--port", "8080",
        "-t", os.environ.get("THREADS", "5"), "-c", "4096", "-np", "1", "--jinja",
        "--reasoning", "off", "--reasoning-budget", "0",
        # a small work batch keeps the cached instructions usable when only the end of the prompt changes
        "-ub", "64"])
