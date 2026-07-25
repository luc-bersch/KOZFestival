#!/usr/bin/env sh
set -eu

signing_dir="${ANDROID_SIGNING_DIR:-/run/android-signing}"
keystore="${FEESTBOUWERS_KEYSTORE_FILE:-$signing_dir/android_release_keystore.jks}"
password_file="${FEESTBOUWERS_KEYSTORE_PASSWORD_FILE:-$signing_dir/android_keystore_password}"

test -r "$keystore"
test -r "$password_file"

password="$(sed -n '1p' "$password_file")"
test -n "$password"

export FEESTBOUWERS_KEYSTORE_FILE="$keystore"
export FEESTBOUWERS_KEYSTORE_PASSWORD="$password"
export FEESTBOUWERS_KEY_ALIAS="${FEESTBOUWERS_KEY_ALIAS:-feestbouwers}"
export FEESTBOUWERS_KEY_PASSWORD="${FEESTBOUWERS_KEY_PASSWORD:-$password}"

exec ./build-release.sh
