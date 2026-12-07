# Context

Knows what Allegra really said when she was interrupted.

Home Assistant does not report how far the Voice PE got in a spoken answer. Context estimates it and publishes the result as one sensor, so Allegra's next turn can say "you had said about: ...".

**How it works**
1. It reads Claude's final answer text from the chat logs (read-only, same method as Phrasebook).
2. It watches the Voice PE's state. An interrupt is: `responding` → `idle`, then `listening` within the window (default 1 s).
3. It estimates the spoken part from how long the answer was spoken: about 0.33 s + 0.0578 s per character (measured on the hub, 10 answers). It takes off a safety margin (default 1 s), cuts at a whole word, and so claims less than was said, never more.
4. It sets `sensor.allegra_context`: state `interrupted` (attributes `spoken`, `full`, `seconds_spoken`, `characters_spoken`, `characters_total`, `at`) or `none`. The sensor clears when the next answer starts, or after `clear_after_seconds`.

Announcements (alarms, timers) are not answers and are ignored.

**Privacy:** nothing leaves the hub. The app writes one sensor state and nothing else.

**Rollback:** stop the app. Remove the line about `sensor.allegra_context` from the Claude prompt.
