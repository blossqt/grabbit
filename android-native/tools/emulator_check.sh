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

shot() {
  adb exec-out screencap -p > "shots/$1.png"
  python3 -m PIL --version >/dev/null 2>&1 || pip install -q pillow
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
# Taps the middle of the first thing on screen with this text.
tap() {
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  local at
  at=$(adb shell cat /sdcard/ui.xml | python3 -c '
import re, sys
found = re.findall(r"text=\"" + re.escape(sys.argv[1]) + r"\"[^>]*?bounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]\"", sys.stdin.read())
if found:
    a, b, c, d = map(int, found[-1])
    print((a + c) // 2, (b + d) // 2)' "$1")
  if [ -z "$at" ]; then fail "nothing on screen says \"$1\""; return 1; fi
  adb shell input tap $at
}

adb shell settings put system screen_off_timeout 1800000
adb shell wm dismiss-keyguard
adb logcat -c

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

say 'scrolling: frame times (drawn by the processor here, so slower than any phone)'
adb shell am force-stop $APP
adb shell am start -W -n $MAIN --ez demo true --es screen home > /dev/null
sleep 5
adb shell dumpsys gfxinfo $APP reset > /dev/null
for _ in 1 2 3 4 5 6; do adb shell input swipe 500 2300 500 700 180; sleep 0.8; done
for _ in 1 2 3 4 5 6; do adb shell input swipe 500 900 500 2300 180; sleep 0.8; done
adb shell dumpsys gfxinfo $APP | grep -E 'Total frames|Janky|percentile|Missed|Slow' | head -20

say 'opening from cold, five times'
for _ in 1 2 3 4 5; do
  adb shell am force-stop $APP; sleep 2
  adb shell am start -W -n $MAIN --ez demo true | grep TotalTime
done
adb logcat -d -b crash | tail -60
adb uninstall $APP

say 'the real downloader'
mkdir -p served && head -c 30000000 /dev/urandom > served/sample.bin
(cd served && python3 -m http.server 8099 >/dev/null 2>&1 &)
adb install -r "$(apk release)" || fail 'the release build does not install'
adb shell pm grant $APP android.permission.POST_NOTIFICATIONS
adb shell appops set $APP MANAGE_EXTERNAL_STORAGE allow
adb logcat -c
adb shell am start -W -a android.intent.action.SEND -t text/plain \
  --es android.intent.extra.TEXT "'have a look http://10.0.2.2:8099/sample.bin'" -n $MAIN | grep TotalTime
sleep 20
shot real-link
tap Download
sleep 12
shot real-list
expected=$(sha256sum served/sample.bin | cut -d' ' -f1)
got=$(adb shell sha256sum /sdcard/Download/Grabbit/sample.bin | cut -d' ' -f1)
if [ "$expected" = "$got" ]; then echo 'the file arrived whole'; else fail "the file did not arrive ($got)"; fi

say 'reopening: the list is there at once, and swiping away ends nothing under way'
adb shell am force-stop $APP; sleep 2
adb shell am start -W -n $MAIN | grep TotalTime
sleep 1; shot real-reopened
adb shell ps -A | grep -E 'python|aria2|grabbit'
adb logcat -d | grep -iE 'grabbit|python|AndroidRuntime|FATAL' | tail -120
adb uninstall $APP

say 'the screen tests'
adb install -r "$(apk debug)" && adb install -r "$(apk androidTest)" || fail 'the test build does not install'
adb shell am instrument -w "$APP.test/androidx.test.runner.AndroidJUnitRunner" | tee shots/tests.txt | tail -80
grep -q '^OK (' shots/tests.txt || fail 'a screen test'

[ $failed = 0 ] && echo 'EMULATOR CHECK PASSED'
exit $failed
