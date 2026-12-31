# Brain bench

Tests small language models as Allegra's local understanding step. It changes nothing in the house.

**On the hub:** install, open the page, press Start. It downloads about 27 GB once (Gemma 4 E2B and Qwen4 35B-A3B), and also measures how soon Allegra would start speaking. The hub answers slowly while it runs.
To compare pinning Vera too: run once as is, then set Vera's `cpu_cores` to `4,5` (two cores) or `5` (one),
restart Vera and run again. Run it before and after fitting the second memory stick; results are saved by memory size.

**On a Mac:** `brew install llama.cpp`, then `sh run_mac.sh`, open http://127.0.0.1:8099 and press Start.
Good for comparing models. Not a prediction of hub speed.
