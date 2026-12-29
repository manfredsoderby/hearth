"""The outside address: Tailscale Funnel to the login-protected listener, and to nothing else."""
import asyncio
import json
import logging
import os
import re

log = logging.getLogger("clubhouse.outside")

BIN = os.environ.get("TAILSCALE_DIR", "/opt/tailscale")
SOCKET = "/tmp/tailscaled.sock"
URL_RE = re.compile(r"https://login\.tailscale\.com/\S+")


class Tunnel:
    def __init__(self, folder, port):
        self.folder, self.port = folder, port
        self.state = {"status": "off", "link": "", "address": ""}
        self.daemon = None

    async def cli(self, *args, timeout=25):
        """(exit code, output). A command that waits for the person is stopped and its output kept."""
        proc = await asyncio.create_subprocess_exec(f"{BIN}/tailscale", f"--socket={SOCKET}", *args,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out = b""

        async def collect():
            nonlocal out
            while chunk := await proc.stdout.read(1024):
                out += chunk
            await proc.wait()

        try:
            await asyncio.wait_for(collect(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        return proc.returncode, out.decode(errors="replace")

    async def start(self):
        if self.daemon and self.daemon.returncode is None:
            return
        self.daemon = await asyncio.create_subprocess_exec(
            f"{BIN}/tailscaled", "--tun=userspace-networking", f"--socket={SOCKET}",
            f"--state={self.folder}/tailscale.state", f"--statedir={self.folder}/tailscale",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await asyncio.sleep(3)

    async def step(self):
        """One look at where things stand, and the next thing to do."""
        await self.start()
        code, out = await self.cli("status", "--json", timeout=10)
        try:
            status = json.loads(out)
        except ValueError:
            self.state = {"status": "starting", "link": "", "address": ""}
            return
        if status.get("BackendState") != "Running":
            link = status.get("AuthURL", "")
            if not link:
                _, said = await self.cli("up", "--hostname=clubhouse", timeout=15)
                found = URL_RE.search(said)
                link = found.group(0) if found else ""
            self.set("sign in", link)
            return
        name = status.get("Self", {}).get("DNSName", "").rstrip(".")
        code, said = await self.cli("funnel", "--bg", f"http://127.0.0.1:{self.port}", timeout=20)
        found = URL_RE.search(said)
        if code == 0 and not found:
            self.set("on", address=f"https://{name}")
        else:
            self.set("allow Funnel", found.group(0) if found else "")

    def set(self, status, link="", address=""):
        new = {"status": status, "link": link, "address": address}
        if new != self.state:
            log.info("Outside access: %s %s", status, link or address)
        self.state = new

    async def run(self, wanted):
        while True:
            try:
                if wanted():
                    await self.step()
            except Exception as e:
                log.warning("Outside access failed: %s", type(e).__name__)
            await asyncio.sleep(20 if self.state["status"] != "on" else 600)
