#!/usr/bin/env bash
# Baut die Debug-APK unter macOS oder Linux (Gegenstück zu build.ps1).
# Aufruf: ./swen3-android/build.sh [--sdk <SDK-Pfad>] [--jdk <JDK-Pfad>]
set -euo pipefail

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"
JDK="${JAVA_HOME:-}"
while [ $# -gt 0 ]; do
    case "$1" in
        --sdk) SDK="$2"; shift 2 ;;
        --jdk) JDK="$2"; shift 2 ;;
        *) echo "Unbekannte Option: $1" >&2; exit 2 ;;
    esac
done

if [ -z "$JDK" ] && [ -x /usr/libexec/java_home ]; then
    JDK="$(/usr/libexec/java_home -v 17 2>/dev/null || /usr/libexec/java_home -v 21 2>/dev/null || true)"
fi
if [ -z "$JDK" ]; then
    echo "JAVA_HOME setzen oder --jdk mit einem JDK (17 oder neuer) angeben." >&2
    exit 1
fi
export JAVA_HOME="$JDK"
export PATH="$JDK/bin:$PATH"

# Neueste installierte Build-Tools und Plattform verwenden.
TOOLS="$(ls -d "$SDK"/build-tools/*/ 2>/dev/null | sort -V | tail -1)"
PLATFORM="$(ls -d "$SDK"/platforms/android-*/ 2>/dev/null | sort -V | tail -1)"
if [ -z "$TOOLS" ] || [ -z "$PLATFORM" ]; then
    echo "Build-Tools oder Android-Plattform fehlen unter $SDK." >&2
    exit 1
fi
TOOLS="${TOOLS%/}"
ANDROID_JAR="${PLATFORM%/}/android.jar"
echo "SDK: $SDK"
echo "Build-Tools: $TOOLS"
echo "Plattform: $ANDROID_JAR"

DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD="$DIR/build"
CLASSES="$BUILD/classes"
MANIFEST="$DIR/AndroidManifest.xml"
UNSIGNED="$BUILD/unsigned.apk"
ALIGNED="$BUILD/aligned.apk"
APK="$BUILD/Paperless-SWEN3.apk"
KEY="$BUILD/debug.keystore"

rm -rf "$CLASSES" "$BUILD/classes.dex" "$UNSIGNED" "$ALIGNED" "$BUILD/resources.zip"
mkdir -p "$CLASSES"

find "$DIR/src" -name '*.java' -print0 \
    | xargs -0 javac --release 8 -Xlint:-options -encoding UTF-8 -classpath "$ANDROID_JAR" -d "$CLASSES"

find "$CLASSES" -name '*.class' -print0 \
    | xargs -0 "$TOOLS/d8" --min-api 24 --lib "$ANDROID_JAR" --output "$BUILD"

"$TOOLS/aapt2" compile --dir "$DIR/res" -o "$BUILD/resources.zip"
"$TOOLS/aapt2" link -I "$ANDROID_JAR" --manifest "$MANIFEST" -o "$UNSIGNED" "$BUILD/resources.zip"
(cd "$BUILD" && "$TOOLS/aapt" add "$UNSIGNED" classes.dex >/dev/null)
"$TOOLS/zipalign" -f 4 "$UNSIGNED" "$ALIGNED"

if [ ! -f "$KEY" ]; then
    keytool -genkeypair -noprompt -keystore "$KEY" -storepass android -keypass android \
        -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 -dname 'CN=SWEN3 Debug'
fi
"$TOOLS/apksigner" sign --ks "$KEY" --ks-pass pass:android --out "$APK" "$ALIGNED"
"$TOOLS/apksigner" verify "$APK"
echo "$APK"
