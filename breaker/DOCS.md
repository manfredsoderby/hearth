# Breaker

A safety stop for Claude's cost on the hub.

**What it watches:** every reply Claude adds to Home Assistant's chat logs (voice, typed Assist, automations, AI tasks). Each reply is one paid call. Its cost is estimated from Haiku 5.5's prices and the token counts: the cached prompt (6,251 tokens, measured 30 Nov 2026) plus the new text in and out (about 4 characters per token). Text is measured, never kept.

**Two money jars.** Each call's cost comes out of a jar that refills at a steady rate:

| Jar | Holds | Refills | Why |
| --- | --- | --- | --- |
| Calls a person started (voice or typed Assist) | $0.05 | $0.20 an hour | The fastest anyone can talk to her (one request per ~8 s, 2 calls each) costs about $0.09 an hour; twice that never runs dry. A loop (a call every 0.6 s, ~$0.62 an hour) empties it in about 7 minutes, after ~$0.07. |
| Calls nobody started (automations, loops) | $0.01 | $0.01 an hour | Nothing in the house calls Claude unasked yet, so any such call is suspect. $0.01 is about 90 normal calls: a loop trips it in about a minute. |

**When a jar runs dry:**
1. Every Assist pipeline that uses Claude switches to Home Assistant's own local agent. Lights, timers and other known commands keep working.
2. The Anthropic integration is disabled, so nothing else can call Claude.
3. A notification explains what happened.

**To switch Claude back on:** restart this app (a hub restart does the same). It puts the pipelines and the integration back as they were, then keeps watching.

All numbers are in the Configuration tab.
