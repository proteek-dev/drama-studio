#!/bin/bash
# Starts Drama Studio on a Mac. The first time, it asks before fetching the app's own small copy of Python.
cd "$(dirname "$0")/.." || exit 1

URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
SHA="d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"
PY="runtime/python/bin/python3"

say() {
  echo "$1"
  [ -n "$STUDIO_ALLOW" ] || /usr/bin/osascript -e 'on run a' -e 'display dialog (item 1 of a) with title "Drama Studio" buttons {"OK"} default button 1' -e 'end run' "$1" >/dev/null 2>&1
  exit 2
}

if [ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" != 1 ]; then
  say "Drama Studio needs a Mac with an Apple chip (M1 or newer). This Mac has an Intel processor."
fi

if [ "$(cat runtime/python/.version 2>/dev/null)" != "$SHA" ] || ! "$PY" -c pass 2>/dev/null; then
  if [ -z "$STUDIO_ALLOW" ]; then
    /usr/bin/osascript -e 'display dialog "To show its setup screen, Drama Studio first needs its own small copy of Python (23 MB, from github.com). It stays inside the Drama Studio folder and changes nothing else on this Mac." & return & return & "You choose everything else on the next screen." with title "Drama Studio" buttons {"Not now", "Allow"} default button "Allow" cancel button "Not now"' >/dev/null 2>&1 || exit 0
  fi
  echo "Fetching Python for Drama Studio..."
  mkdir -p runtime/downloads runtime/new || say "Drama Studio can't write to its own folder. Move the folder to a place of yours, such as Documents, and try again."
  file="runtime/downloads/python.tar.gz"
  for try in 1 2; do
    /usr/bin/curl -fL# --retry 3 -C - -o "$file" "$URL"
    [ "$(/usr/bin/shasum -a 256 "$file" 2>/dev/null | cut -d' ' -f1)" = "$SHA" ] && good=1 && break
    rm -f "$file"
  done
  [ -n "$good" ] || say "Python couldn't be fetched. Check the internet connection and start Drama Studio again."
  /usr/bin/tar -xzf "$file" -C runtime/new && rm -rf runtime/python && mv runtime/new/python runtime/python && echo "$SHA" > runtime/python/.version || say "Python couldn't be unpacked. Check that the disk isn't full."
  rm -f "$file"; rmdir runtime/new
fi

export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH PYTHONHOME
if [ "$1" = app ]; then exec "$PY" studio/launch.py --app; fi  # the Mac app, which shows the studio in its own window
"$PY" studio/launch.py || exit 1
[ -n "$1" ] || echo "Drama Studio is open in its own window. You can close this one."
