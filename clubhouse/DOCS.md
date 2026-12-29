# Clubhouse

The household's own page, run on the hub and opened from the sidebar (behind the Home Assistant login).

- First start: the page asks for a file and copies the page and its data into the app's storage (in hub backups).
- Its shopping list and Home Assistant's shopping list are one list, both ways, within about 20 seconds.

## Away from home

Turn on `outside` and restart. The first page you see then asks you to choose a password (each person does this
from their own Home Assistant login). The same page shows two Tailscale links to approve: sign in, and allow
Funnel. After that it shows the address. Only this page is reachable there, behind the name and password.
No address is opened before at least one password is set. Turn `outside` off to close it.
