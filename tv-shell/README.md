# Hearth TV shell

A thin Android TV app for the Chromecast with Google TV: one full-screen WebView.
v0.0.1 opens a bundled graphics test (assets/gltest.html) and writes its result to logcat (tag HearthTV, line HEARTH_RESULT).
Later versions show the home page served by the hub.

Build (no Gradle): `ANDROID_HOME=<sdk> ./build.sh` (needs build-tools 35.0.0 and platform android-35).
A local debug keystore is made on first build; it is not in the repo.

Install: `adb install -r build/hearth-tv.apk`. Open another page: `adb shell am start -n com.hearth.tv/.MainActivity --es url <url>`.
Remove: `adb uninstall com.hearth.tv`.
