"""List link: sends new shopping-list items to a Claude scheduled task, which adds them to the household's own list.

Only outgoing calls. Items are collected until the list has been quiet for a moment, then sent in one request, so
a row of additions costs one run. An item is marked sent only when the request is accepted; otherwise it waits.
What happens to the item after that is the task's job: this app cannot see it.
"""
import asyncio
import json
import logging
import os
import time
from pathlib import Path

import aiohttp

log = logging.getLogger("shoplink")

HA = os.environ.get("HA_URL", "http://supervisor/core/api")
STATE = Path(os.environ.get("STATE_FILE", "/data/state.json"))
SENSOR = "sensor.allegra_shopping_link"
SPEAKER = "sensor.voice_id_speaker"
POLL_S = 15
MIN_GAP_S = 150          # the fire address allows 30 calls an hour
RETRY_S = 300
BATCH, LONGEST = 20, 80  # the task refuses more


class Link:
    def __init__(self, entity, fire_url, token, wait_s, state_file=STATE, clock=time.time):
        self.entity, self.fire_url, self.token = entity, fire_url.strip(), token.strip()
        self.wait_s, self.file, self.clock = wait_s, Path(state_file), clock
        try:
            saved = json.loads(self.file.read_text())
        except (OSError, ValueError):
            saved = None
        self.first = saved is None
        saved = saved or {}
        self.sent = set(saved.get("sent", []))
        self.pending = saved.get("pending", {})   # uid -> {"name", "who"}
        self.changed = self.next_try = 0.0
        self.status = "waiting"

    def save(self):
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"sent": sorted(self.sent), "pending": self.pending}))
        tmp.replace(self.file)

    def see(self, items, who=""):
        """Take in the open items now on the list."""
        open_now = {i["uid"]: str(i.get("summary", "")).strip() for i in items}
        if self.first:                  # what was there before the app is not sent
            self.first, self.sent = False, set(open_now)
            self.save()
            return
        before = json.dumps(self.pending, sort_keys=True)
        for uid, name in open_now.items():
            if uid in self.sent or not name:
                continue
            old = self.pending.get(uid)
            self.pending[uid] = {"name": name[:LONGEST], "who": old["who"] if old else who}
        for uid in list(self.pending):  # ticked off, removed or split before it was sent
            if uid not in open_now:
                del self.pending[uid]
        self.sent &= set(open_now)
        if json.dumps(self.pending, sort_keys=True) != before:
            self.changed = self.clock()
            self.save()

    def due(self):
        now = self.clock()
        return bool(self.pending and self.fire_url and self.token
                    and now - self.changed >= self.wait_s and now >= self.next_try)

    def batch(self):
        """Uids and the text for one request: the oldest waiting items added by the same person."""
        first = next(iter(self.pending.values()))
        uids = [u for u, v in self.pending.items() if v["who"] == first["who"]][:BATCH]
        return uids, json.dumps({"items": [self.pending[u]["name"] for u in uids], "who": first["who"]},
                                ensure_ascii=False)

    async def send(self, session):
        uids, text = self.batch()
        headers = {"Authorization": f"Bearer {self.token}", "anthropic-version": "2023-06-01",
                   "anthropic-beta": "experimental-cc-routine-2026-04-01"}
        try:
            async with session.post(self.fire_url, json={"text": text}, headers=headers,
                                    timeout=aiohttp.ClientTimeout(total=30)) as r:
                code = r.status
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            code = type(e).__name__
        if code == 200:
            for u in uids:
                self.sent.add(u)
                del self.pending[u]
            self.next_try, self.status = self.clock() + MIN_GAP_S, "sent"
            log.info("Sent %d item(s)", len(uids))
        else:
            self.next_try = self.clock() + RETRY_S
            self.status = "token refused" if code in (401, 403) else "failed"
            log.warning("Not sent (%s); %d item(s) wait", code, len(self.pending))
        self.save()

    def report(self):
        status = self.status if self.fire_url and self.token else "not set up"
        return {"state": status, "attributes": {"friendly_name": "Shopping list link", "waiting": len(self.pending)}}


async def step(link, session, ha):
    """One round: read the list, send if due, publish the sensor."""
    async with session.post(f"{HA}/services/todo/get_items?return_response", headers=ha,
                            json={"entity_id": link.entity, "status": ["needs_action"]}) as r:
        r.raise_for_status()
        items = (await r.json())["service_response"][link.entity]["items"]
    who = ""
    async with session.get(f"{HA}/states/{SPEAKER}", headers=ha) as r:
        if r.status == 200:
            who = (await r.json()).get("state", "")
    link.see(items, "" if who in ("unknown", "unavailable", "none") else who)
    if link.due():
        await link.send(session)
    async with session.post(f"{HA}/states/{SENSOR}", headers=ha, json=link.report()) as r:
        r.raise_for_status()


async def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(), format="%(asctime)s %(message)s")
    link = Link(os.environ.get("LIST_ENTITY") or "todo.shopping_list", os.environ.get("FIRE_URL", ""),
                os.environ.get("TOKEN", ""), int(os.environ.get("WAIT_S") or 45))
    ha = {"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}"}
    if not (link.fire_url and link.token):
        log.info("Not set up: add the address and token on the Configuration tab")
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                await step(link, session, ha)
            except Exception as e:  # the hub restarting must not stop the app
                log.warning("Round failed: %s", type(e).__name__)
            await asyncio.sleep(POLL_S)


if __name__ == "__main__":
    asyncio.run(main())
