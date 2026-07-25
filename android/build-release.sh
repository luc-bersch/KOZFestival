#!/usr/bin/env sh
set -eu

: "${FEESTBOUWERS_KEYSTORE_FILE:?Stel FEESTBOUWERS_KEYSTORE_FILE in.}"
: "${FEESTBOUWERS_KEYSTORE_PASSWORD:?Stel FEESTBOUWERS_KEYSTORE_PASSWORD in.}"
: "${FEESTBOUWERS_KEY_ALIAS:?Stel FEESTBOUWERS_KEY_ALIAS in.}"
: "${FEESTBOUWERS_KEY_PASSWORD:?Stel FEESTBOUWERS_KEY_PASSWORD in.}"

if [ ! -r "$FEESTBOUWERS_KEYSTORE_FILE" ]; then
  echo "Keystore is niet leesbaar: $FEESTBOUWERS_KEYSTORE_FILE" >&2
  exit 1
fi

if [ -x ./gradlew ]; then
  build_command=./gradlew
elif command -v gradle >/dev/null 2>&1; then
  build_command=gradle
else
  echo "Gradle ontbreekt. Open deze map in Android Studio of installeer Gradle 8.11.1." >&2
  exit 1
fi

"$build_command" --no-daemon :app:clean :app:assembleRelease

apk="app/build/outputs/apk/release/app-release.apk"
if [ ! -f "$apk" ]; then
  echo "De release-APK is niet aangemaakt." >&2
  exit 1
fi

echo "Gesigneerde APK: $apk"
