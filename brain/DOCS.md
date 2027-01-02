# Local brain

Runs Qwen4 35B-A3B on the hub (about 24 GB on disk, about 13 GB of memory) and installs the **Allegra Local** conversation agent.

**Set up**
1. Start the app. The first start downloads the model.
2. Restart Home Assistant once.
3. Settings, Devices and services, Add integration, "Allegra Local". Choose the Claude agent as the back-up.
4. Settings, Voice assistants: add a second assistant, copy Allegra's settings, and set its conversation agent to "Allegra Local".
   Keep "Prefer handling commands locally" on.

**What it does.** Commands Home Assistant already understands stay as they are. When it cannot make sense of the words it
stays quiet, and listens once more only if nothing is making noise. Anything else goes to the local model,
which answers and can switch lights, set timers and reminders, control music, set wake-ups, read and change the shopping list and reminders,
and look back in the journal. General knowledge it answers itself.
News and specialist questions, and anything the model cannot answer in time, go to Claude.

**Notes about your home.** Put facts and house rules in `allegra_local/home.md` in the Home Assistant config folder.
She reads them with her instructions. Keep it short: every line costs time after a restart.

**Getting better.** At 04:00 she looks at the last day's failures, writes notes that would have helped, and tests each
one. Those that pass show up under the bell. Nothing is used until you say "approve suggestion 1". Approved notes are
in `allegra_local/learned.md`; delete a line to undo it. Her own log of the last sentences is `allegra_local/turns.jsonl`; the nightly review drops everything
older than a day.

**Remove it.** Delete the second assistant and the integration, then uninstall the app and delete
`custom_components/allegra_local`.
