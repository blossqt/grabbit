#!/usr/bin/env bash
# Runs the native app on the emulator CI starts: pictures of each screen, how long opening takes,
# frame times while scrolling, the screen tests, and a real download through the real downloader.
#
#   bash android-native/tools/emulator_check.sh <folder of APKs>
#
# Each picture is also printed into the log, small, between markers, as text.
set -uo pipefail
APKS="$1"
APP=com.grabbit.nativeapp
MAIN=$APP/.MainActivity
mkdir -p shots
failed=0
say() { printf '\n>> %s\n' "$*"; }
fail() { echo "FAILED: $*"; failed=1; }
apk() {   # apk <release|demo|debug|androidTest>
  if [ "$1" = androidTest ]; then find "$APKS" -path '*androidTest*' -name '*.apk' | head -1
  else find "$APKS" -path "*/$1/*" -name '*.apk' | grep -v androidTest | head -1; fi
}

# A launcher ANR can cover the app even when Android reports Grabbit as focused.
dismiss_launcher() {
  local button
  button=$(python3 android-native/tools/launcher_dialog.py) || return 1
  [ -n "$button" ] || return 1
  echo "Closing stalled launcher in the disposable emulator"
  adb shell input tap $button
  sleep 2
}

check_launcher() {
  if [ "$1" = home-light ] || [ "$1" = real-link ] || [ "$1" = speed ] ||
     adb shell dumpsys window windows | grep -iE '(not responding|ANR|Application Error).*(launcher|quickstep)' >/dev/null; then
    if timeout 12 adb shell uiautomator dump /sdcard/dialog.xml >/dev/null 2>&1; then
      adb shell cat /sdcard/dialog.xml | dismiss_launcher || true
    fi
  fi
}

shot() {
  check_launcher "$1"
  adb exec-out screencap -p > "shots/$1.png"
  python3 - "$1" <<'PY'
import base64, io, sys
from PIL import Image
picture = Image.open(f'shots/{sys.argv[1]}.png').convert('RGB')
picture.thumbnail((480, 1100))
out = io.BytesIO()
picture.save(out, 'JPEG', quality=62)
print(f'@@SHOT {sys.argv[1]} {base64.b64encode(out.getvalue()).decode()}')
PY
}
# Until some text is on screen and on its own: waitfor <text> <seconds>
waitfor() {
  local until=$((SECONDS + $2))
  while [ $SECONDS -lt $until ]; do
    adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
    adb shell cat /sdcard/ui.xml | grep -q "text=\"$1\"" && return 0
    sleep 1
  done
  fail "\"$1\" never came on screen"; return 1
}
# Taps the middle of the first thing on screen with this text.
tap() {
  timeout 15 adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 || {
    fail "Could not inspect the emulator screen"; return 1
  }
  adb shell cat /sdcard/ui.xml > shots/real-link.xml
  if dismiss_launcher < shots/real-link.xml; then
    timeout 15 adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 || {
      fail "Could not inspect the screen after closing the launcher"; return 1
    }
    adb shell cat /sdcard/ui.xml > shots/real-link.xml
  fi
  local at
  at=$(python3 -c '
import re, sys
found = re.findall(r"text=\"" + re.escape(sys.argv[1]) + r"\"[^>]*?bounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]\"", sys.stdin.read(), re.I)
if found:
    a, b, c, d = map(int, found[-1])
    print((a + c) // 2, (b + d) // 2)' "$1" < shots/real-link.xml)
  if [ -z "$at" ]; then fail "nothing on screen says \"$1\""; return 1; fi
  adb shell input tap $at
}

adb shell settings put system screen_off_timeout 1800000
adb shell settings put global hide_error_dialogs 1     # the emulator's own home screen stalls
# Keep the same logical viewport with fewer pixels for software rendering.
adb shell wm size 720x1560
adb shell wm density 240
adb shell wm dismiss-keyguard
# Complete the launcher's first-run work before benchmarking the app.
adb shell am start -W -a android.intent.action.MAIN -c android.intent.category.HOME
python3 -c 'import PIL' || pip install -q pillow
sleep 10
adb logcat -c

# One page, six swipes. Android keeps the last 120 frames only, so they are read after each.
scroll() {
  adb shell am force-stop $APP
  adb shell am start -W -n $MAIN --ez demo true --es screen $2 > /dev/null
  sleep 6
  adb shell dumpsys gfxinfo $APP reset > /dev/null
  for go in '360 1150 360 350' '360 1150 360 350' '360 450 360 1150' '360 450 360 1150' '360 1150 360 350' '360 450 360 1150'; do
    adb shell input swipe $go 180; sleep 0.9
    adb shell dumpsys gfxinfo $APP framestats
  done | python3 android-native/tools/frames.py "$1 $2"
}
state() { adb shell dumpsys package dexopt | grep -A4 "\[$APP\]" | grep -oE 'status=[a-z-]+|\[status[^]]*\]' | head -1; }

if [ "${2:-}" = quick ]; then
  say 'quick: does it install, open and scroll, and is it compiled when asked'
  adb install "$(apk demo)" || fail 'the demo build does not install'; state
  for page in settings home; do scroll 'just installed' $page; done
  adb shell appops set $APP REQUEST_INSTALL_PACKAGES allow
  adb shell am force-stop $APP; adb shell am start -W -n $MAIN --ez demo true --es screen settings
  sleep 12; shot speed; tap 'Speed up now'; sleep 12; shot asked
  tap Update; sleep 25; shot updated; adb logcat -d | grep -E 'GrabbitPrepare|PackageInstallerSession' | tail -8
  state | tee now; grep -q speed-profile now || fail 'it is not compiled after asking'
  for page in settings home home search; do scroll 'after speeding up' $page; done
  adb shell cmd package compile -m speed-profile -f $APP > /dev/null; state
  for page in settings home; do scroll 'compiled by hand' $page; done
  shot after
  adb shell am force-stop $APP; adb shell am start -W -n $MAIN --ez demo true --es screen home > /dev/null; sleep 6
  for page in Details Rename; do    # what holding a finished download down offers
    adb shell input swipe 180 700 180 700 900; sleep 2; shot "held-$page"
    tap $page && { sleep 3; shot "$page"; }
    adb shell input keyevent BACK; sleep 1; adb shell input keyevent BACK; sleep 2
    adb shell am start -n $MAIN --ez demo true --es screen home > /dev/null; sleep 3
  done
  adb logcat -d -b crash | tail -40
  [ $failed = 0 ] && echo 'QUICK CHECK PASSED'; exit $failed
fi

say 'the screens, with made-up downloads'
adb install -r "$(apk demo)" || fail 'the demo build does not install'
adb shell pm grant $APP android.permission.POST_NOTIFICATIONS
adb shell cmd package compile -m speed-profile -f $APP
for dark in false true; do
  for screen in home search downloading settings link post error select; do
    adb shell am force-stop $APP
    adb shell am start -W -n $MAIN --ez demo true --es screen $screen --ez dark $dark | grep -E 'TotalTime|Error'
    sleep 5
    shot "$screen-$([ $dark = true ] && echo dark || echo light)"
  done
done

say 'scrolling: the time the app itself takes for each frame'
# As it is when put on by hand: Android compiles it only once the phone lies idle on its charger.
adb uninstall $APP; adb install "$(apk demo)" > /dev/null; state
for page in settings home downloading search; do scroll 'just installed' $page; done
# With its profile beside it, which is how a shop puts an app on.
dm=$(find "$APKS" -path '*demo*' -name '*.dm' | sort | tail -1)
if [ -n "$dm" ]; then
  adb uninstall $APP; mkdir -p beside; cp "$(apk demo)" beside/base.apk; cp "$dm" beside/base.dm
  adb install-multiple beside/base.apk beside/base.dm; state
  for page in settings home; do scroll 'with its profile' $page; done
fi
adb shell cmd package compile -m speed-profile -f $APP; state
for page in settings home downloading search; do scroll 'compiled' $page; done

say 'opening from cold, five times'
for _ in 1 2 3 4 5; do
  adb shell am force-stop $APP; sleep 2
  adb shell am start -W -n $MAIN --ez demo true | grep TotalTime
done
adb logcat -d -b crash | tail -60
adb uninstall $APP

say 'the real downloader'
mkdir -p served && head -c 30000000 /dev/urandom > served/sample.bin
# No background shell may retain the CI runner's output pipes. Stop the
# fixture server even on an interrupted run.
python3 -m http.server 8099 --directory served </dev/null >/dev/null 2>&1 &
server=$!
stop_server() {
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
}
trap stop_server EXIT
adb install -r "$(apk release)" || fail 'the release build does not install'
adb shell pm grant $APP android.permission.POST_NOTIFICATIONS
adb shell appops set $APP MANAGE_EXTERNAL_STORAGE allow
adb logcat -c
adb shell am start -W -a android.intent.action.SEND -t text/plain \
  --es android.intent.extra.TEXT "'have a look http://10.0.2.2:8099/sample.bin'" -n $MAIN | grep TotalTime
waitfor sample.bin 90              # the first start unpacks Python, slowly here
shot real-link
tap Download
# Allow for cold extraction of the download tools on the emulator.
for _ in {1..60}; do
  bytes=$(adb shell stat -c %s /sdcard/Download/Grabbit/sample.bin 2>/dev/null || true)
  if [ "$bytes" = "30000000" ]; then break; fi
  sleep 1
done
shot real-list
expected=$(sha256sum served/sample.bin | cut -d' ' -f1)
got=$(adb shell sha256sum /sdcard/Download/Grabbit/sample.bin | cut -d' ' -f1)
if [ "$expected" = "$got" ]; then echo 'the file arrived whole'; else fail "the file did not arrive ($got)"; fi

stop_server
trap - EXIT

say 'reopening: the list is there at once, and swiping away ends nothing under way'
adb shell am force-stop $APP; sleep 2
adb shell am start -W -n $MAIN | grep TotalTime
sleep 1; shot real-reopened
adb shell ps -A | grep -E 'python|aria2|grabbit'
adb logcat -d | grep -E 'GrabbitPython|GrabbitEngine|AndroidRuntime: [^S>]|FATAL' | cut -c1-200 | tail -60
adb uninstall $APP

say 'the screen tests'
adb install -r "$(apk debug)" && adb install -r "$(apk androidTest)" || fail 'the test build does not install'
timeout 300 adb shell am instrument -w "$APP.test/androidx.test.runner.AndroidJUnitRunner" | tee shots/tests.txt | tail -80
grep -q '^OK (' shots/tests.txt || fail 'a screen test'

[ $failed = 0 ] && echo 'EMULATOR CHECK PASSED'
exit $failed
