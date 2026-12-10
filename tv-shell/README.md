# Hearth TV shell

A thin Android TV app for the Chromecast with Google TV: one full-screen WebView.
v0.0.2 opens Allegra's light look (assets/look/), looping idle, listening, thinking and responding, and logs frame times (HEARTH_PERF).
The graphics test is still there: `--es url file:///android_asset/gltest.html`.

Light look: the tuning page's shader with the heavy parts baked (maps to float textures once, filament noise per copy,
glow at half size with a separable blur); about 6 texture reads per pixel. `?ref=1` runs the tuning page's original shader
for comparison; compare.py renders both at 1920x1080 and reports PSNR (30 Nov: 48-57 dB for all four modes).

Fail-safe (agreed 27 Nov, before anything ships): Android thermal status MODERATE -> low power (30 fps);
SEVERE -> the page stops and the app closes. `--ei minutes N` closes after N minutes. Back, Home or TV off closes it.
Test it with `adb shell cmd thermalservice override-status 2|3`, then `reset`.

Build (no Gradle): `ANDROID_HOME=<sdk> ./build.sh` (needs build-tools 35.0.0 and platform android-35).
A local debug keystore is made on first build; it is not in the repo.

Screensaver (0.0.7): after 5 min without a remote key the shell loads the screensaver page (default `http://192.168.1.54:8098/`, the Screensaver photos app);
any key goes back to the page before; the app closes after 2 h of screensaver. Extras: `--es saver <url>`, `--ei idle_minutes N` (0 = off), `--ei saver_minutes N`.
0.0.7 is signed with a new debug key: uninstall 0.0.6 before installing it.

Install: `adb install -r build/hearth-tv.apk`. Open another page: `adb shell am start -n com.hearth.tv/.MainActivity --es url <url>`.
Remove: `adb uninstall com.hearth.tv`.
