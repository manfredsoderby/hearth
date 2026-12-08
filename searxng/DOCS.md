# SearXNG

Private web-search backend for Allegra's lookup layer. It is the official SearXNG image with a small fixed engine list and JSON output, reached only by other apps on the hub at `http://2cc80adb-searxng:8080/search?q=...&format=json`. No network port; the admin can open its page through Home Assistant (ingress).

## What leaves the house
Every search sends its query text to the outside engines in the list (Wikipedia, Wikidata, DuckDuckGo, Brave, Mojeek, Bing News, Wikinews). No name, no house data. SearXNG removes tracking from the requests but the engines still see the query and the hub's address.

## Options
| Option | Default | Meaning |
|---|---|---|
| engines | see config | Engines kept; all others are off. Names must match SearXNG's engine names. |
| request_timeout | 2.5 s | Wait for one engine. |
| max_request_timeout | 4.0 s | Upper limit for the whole search. |
| workers | 1 | Server processes (more = more memory). |
| contact_url | the Hearth repository | Wikipedia and Wikidata require a contact address in the request header; this public page is used. |

## Notes
- The limiter is off (private use); the secret key is made once and kept in the app's own folder.
- Rollback: stop and uninstall the app. Nothing else depends on it until the lookup layer exists.
