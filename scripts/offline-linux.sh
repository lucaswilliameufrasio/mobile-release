#!/bin/bash
# For a disposable GitHub-hosted Ubuntu runner. Never run project code as root.
set -euo pipefail
[[ $# -gt 0 && "$(id -u)" != 0 ]]
sudo /usr/bin/unshare --net /bin/bash -ec '
  /usr/sbin/ip link set lo up
  user=$1
  shift
  exec /usr/sbin/runuser -u "$user" -- /usr/bin/env -i "$@"
' _ "$(id -un)" HOME="$HOME" PATH="$PATH" JAVA_HOME="$JAVA_HOME" \
  ANDROID_HOME="$ANDROID_HOME" SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH" NUMBER="$NUMBER" "$@"
