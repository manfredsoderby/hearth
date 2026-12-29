# List link

Sends new items on the shopping list to a Claude scheduled task, which adds them to the household's own list.
The task and its token are made on claude.ai; paste the task's address and token on the Configuration tab.

- Items already on the list when the app first runs are not sent.
- Items added before the address and token are filled in are sent once they are.
- `sensor.allegra_shopping_link`: not set up, waiting, sent, failed or token refused. "sent" means the request was
  accepted, not that the task finished.
- One way only: ticking an item off elsewhere does not tick it off here.
- Only item names and the recognised speaker's name leave the hub.
