#!/bin/bash
# Build Hearth TV without Gradle: aapt2 + javac + d8 + apksigner.
set -euo pipefail
SDK=${ANDROID_HOME:-$HOME/android-sdk}; BT=$SDK/build-tools/35.0.0; JAR=$SDK/platforms/android-35/android.jar
cd "$(dirname "$0")"; rm -rf build; mkdir -p build/classes build/dex
$BT/aapt2 compile --dir res -o build/res.zip
$BT/aapt2 link -I $JAR --manifest AndroidManifest.xml -A assets -o build/unsigned.apk --java build/gen build/res.zip
javac -source 11 -target 11 -classpath $JAR -d build/classes $(find src build/gen -name '*.java') 2>&1 | grep -v '^warning\|^Picked up\|^1 warning' || true
$BT/d8 --lib $JAR --min-api 28 --output build/dex $(find build/classes -name '*.class')
cp build/unsigned.apk build/aligned-in.apk
(cd build/dex && zip -q ../aligned-in.apk classes.dex)
$BT/zipalign -f 4 build/aligned-in.apk build/aligned.apk
[ -f debug.keystore ] || keytool -genkeypair -keystore debug.keystore -storepass android -keypass android -alias hearth -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Hearth TV" >/dev/null 2>&1
$BT/apksigner sign --ks debug.keystore --ks-pass pass:android --ks-key-alias hearth --out build/hearth-tv.apk build/aligned.apk
$BT/apksigner verify build/hearth-tv.apk && ls -la build/hearth-tv.apk
