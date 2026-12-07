#!/usr/bin/env bash
set -euo pipefail
cd "$(cd "$(dirname "$0")/.." && pwd)"
: "${JAVA_HOME:?Use JDK 17 and set JAVA_HOME}"
: "${ROAD_CREW_KEYSTORE:?Absolute path to your private PKCS12 signing keystore}"
: "${ROAD_CREW_KEY_PASS:?Set the signing password securely in the environment}"
ANDROID_JAR="${ANDROID_JAR:-${ANDROID_HOME:-}/platforms/android-35/android.jar}"
BUILD_TOOLS="${BUILD_TOOLS:-${ANDROID_HOME:-}/build-tools/35.0.0}"
export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"
OUT="${1:-../Road_Crew_Android_v0.2.0.apk}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/assets/web" "$WORK/classes" "$WORK/dex"
cp public/index.html public/app.css public/app.js "$WORK/assets/web/"
"$BUILD_TOOLS/aapt2" compile --dir android/res -o "$WORK/res.zip"
"$BUILD_TOOLS/aapt2" link -I "$ANDROID_JAR" --manifest android/AndroidManifest.xml -A "$WORK/assets" -o "$WORK/base.apk" "$WORK/res.zip"
"$JAVA_HOME/bin/javac" --release 8 -classpath "$ANDROID_JAR" -d "$WORK/classes" $(find android/java -name '*.java' -print)
"$JAVA_HOME/bin/jar" cf "$WORK/classes.jar" -C "$WORK/classes" .
"$BUILD_TOOLS/d8" --min-api 26 --lib "$ANDROID_JAR" --output "$WORK/dex" "$WORK/classes.jar"
"$JAVA_HOME/bin/jar" uf "$WORK/base.apk" -C "$WORK/dex" classes.dex
"$BUILD_TOOLS/zipalign" -f -p 4 "$WORK/base.apk" "$WORK/aligned.apk"
"$BUILD_TOOLS/apksigner" sign --ks "$ROAD_CREW_KEYSTORE" --ks-key-alias roadcrew --ks-pass env:ROAD_CREW_KEY_PASS --key-pass env:ROAD_CREW_KEY_PASS --v1-signing-enabled false --v2-signing-enabled true --v3-signing-enabled true --out "$OUT" "$WORK/aligned.apk"
"$BUILD_TOOLS/apksigner" verify --verbose --print-certs "$OUT"
