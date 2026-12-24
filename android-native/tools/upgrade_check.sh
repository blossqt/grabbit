#!/usr/bin/env bash
# Does the native app, built under the old app's id, install as an update over the old
# Python/Kivy Grabbit and keep the list, the settings and the files? Run on a CI emulator
# whose image can also run arm64 programs, and which allows "adb root".
#
#   bash android-native/tools/upgrade_check.sh <old APK> <new APK>
#
# Everything found is in the log, pictures included (small, between markers, as text).
set -uo pipefail
OLD="$1"
NEW="$2"
PKG=com.grabbit.downloader
OLD_MAIN=$PKG/org.kivy.android.PythonActivity
FILES=/data/data/$PKG/files
HERE=android-native/tools
mkdir -p shots seed after
failed=0
say() { printf '\n>> %s\n' "$*"; }
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; failed=1; }
warn() { echo "::warning::$*"; }
logs() {
  say 'the end of the log'
  adb logcat -d -b crash | tail -60
  adb logcat -d | grep -E 'com\.grabbit|Grabbit|python|AndroidRuntime|FATAL|PackageManager' | cut -c1-220 | tail -120
}
stop() { logs; echo 'UPGRADE CHECK FAILED'; exit 1; }
alive() { [ -n "$(adb shell pidof $PKG </dev/null)" ]; }
downloader() { adb shell 'pgrep -f "native_mai[n]"' </dev/null | grep -q '[0-9]'; }
info() { adb shell dumpsys package $PKG </dev/null | grep -m1 -oE "$1=.*" | cut -d= -f2- | tr -d '\r'; }

dump() {   # the screen's text, into shots/ui.xml
  : > shots/ui.xml
  timeout 20 adb shell uiautomator dump /sdcard/ui.xml </dev/null >/dev/null 2>&1 || return 1
  adb shell cat /sdcard/ui.xml </dev/null > shots/ui.xml
  # The emulator's own home screen stalls at times, over whatever is on screen.
  local button
  button=$(python3 $HERE/launcher_dialog.py < shots/ui.xml 2>/dev/null) || true
  if [ -n "$button" ]; then adb shell input tap $button </dev/null; sleep 2; return 1; fi
}

shot() {
  dump || true
  adb exec-out screencap -p > "shots/$1.png"
  python3 - "$1" <<'PY' || warn "no picture $1"
import base64, io, sys
from PIL import Image
picture = Image.open(f'shots/{sys.argv[1]}.png').convert('RGB')
picture.thumbnail((480, 1100))
out = io.BytesIO()
picture.save(out, 'JPEG', quality=62)
print(f'@@SHOT {sys.argv[1]} {base64.b64encode(out.getvalue()).decode()}')
PY
}

# The list, settings and files, put where the old app keeps them, as its own.
seed() {
  local uid context name path sum
  uid=$(adb shell stat -c %u /data/data/$PKG | tr -d '\r')
  context=$(adb shell stat -c %C /data/data/$PKG | tr -d '\r')
  adb shell "mkdir -p $FILES/grabbit $FILES/app/Download $FILES/app/old_code $FILES/.kivy /sdcard/Download/Grabbit"
  adb shell "rm -f $FILES/grabbit/tasks.* $FILES/grabbit/settings.*"
  adb push seed/tasks.json $FILES/grabbit/tasks.json >/dev/null || return 1
  adb push seed/settings.json $FILES/grabbit/settings.json >/dev/null || return 1
  while read -r name path sum; do
    adb push "seed/$name" "$path" </dev/null >/dev/null || return 1
  done < seed/files.txt
  # Leftovers of the old program, for the new one to clear away.
  adb shell "echo old > $FILES/app/leftover.pyc; echo old > $FILES/app/old_code/module.py"
  adb shell "[ -e $FILES/.kivy/config.ini ] || echo old > $FILES/.kivy/config.ini"
  adb shell "chown -R $uid:$uid $FILES && chmod 771 $FILES && chmod -R u+rwX,g+rX $FILES"
  # restorecon alone can leave out the app's own SELinux categories: take its folder's.
  adb shell "restorecon -R /data/data/$PKG; chcon -R '$context' $FILES"
}

python3 -c 'import PIL' || pip install -q pillow
python3 $HERE/upgrade_data.py seed seed || { echo 'FAIL: could not write the test data'; exit 1; }

adb root >/dev/null; sleep 3; adb wait-for-device
[ "$(adb shell id -u | tr -d '\r')" = 0 ] || { echo 'FAIL: no root on this emulator image'; exit 1; }
adb shell settings put system screen_off_timeout 1800000
adb shell settings put global hide_error_dialogs 1
adb shell wm size 720x1560
adb shell wm density 240
adb shell wm dismiss-keyguard
sleep 10
echo "Android $(adb shell getprop ro.build.version.release | tr -d '\r'), programs it runs: $(adb shell getprop ro.product.cpu.abilist | tr -d '\r')"

say 'the old app'
adb logcat -c
adb install "$OLD" || { fail 'the old APK does not install (does this image run arm64?)'; stop; }
echo "installed: versionName $(info versionName), versionCode $(info versionCode)"
adb shell appops set $PKG MANAGE_EXTERNAL_STORAGE allow
adb shell pm grant $PKG android.permission.POST_NOTIFICATIONS
adb shell am start -n $OLD_MAIN
old_runs=0
for _ in $(seq 1 45); do
  sleep 2
  if alive && adb shell "[ -d $FILES/grabbit ]"; then old_runs=1; break; fi
done
sleep 10
shot old-first-start
if [ $old_runs = 1 ] && alive; then
  echo 'the old app runs here and made its data folder'
else
  old_runs=0
  warn 'the old app does not run on this emulator: going on with seeded data only'
  adb logcat -d | grep -E 'python|AndroidRuntime|FATAL|ndk_translation|DEBUG' | cut -c1-220 | tail -40
fi

say 'the data'
adb shell am force-stop $PKG
seed || { fail 'could not seed the data'; stop; }
if [ $old_runs = 1 ]; then
  adb shell am start -n $OLD_MAIN; sleep 45
  shot home-before
  adb shell am force-stop $PKG
  # What that run wrote is put back as it was, so that the comparison is exact.
  seed || { fail 'could not seed the data again'; stop; }
else
  warn 'no picture of Home before the update'
fi
adb shell "ls -lZ $FILES $FILES/grabbit $FILES/app /sdcard/Download/Grabbit"

say 'the update'
first=$(info firstInstallTime)
uid=$(adb shell stat -c %u /data/data/$PKG | tr -d '\r')
sleep 3
if adb install -r "$NEW"; then pass 'the new APK installs over the old one'
else fail 'the new APK does not install over the old one'; stop; fi
name=$(info versionName)
echo "installed: versionName $name, versionCode $(info versionCode)"
[ "$name" = 1.6.0 ] && pass 'versionName is 1.6.0' || fail "versionName is $name, not 1.6.0"
now=$(info firstInstallTime)
[ -n "$first" ] && [ "$now" = "$first" ] && pass 'firstInstallTime is unchanged' || fail "firstInstallTime went from '$first' to '$now'"
[ "$(adb shell stat -c %u /data/data/$PKG | tr -d '\r')" = "$uid" ] && pass 'the app keeps its user id' || fail 'the user id changed'

say 'the new app, started by the old name'
adb logcat -c
started=$(adb shell am start -W -n $OLD_MAIN 2>&1)
echo "$started"
if echo "$started" | grep -qE 'Error|Exception'; then fail 'the old component name does not start'
else pass 'the old component name starts'; fi
up=0
for _ in $(seq 1 90); do downloader && { up=1; break; }; sleep 2; done
[ $up = 1 ] && pass 'the downloader came up' || fail 'the downloader never came up'
# Time to read the list, save it and clear the old program away.
for _ in $(seq 1 30); do
  [ "$(adb shell "ls -A $FILES/app 2>/dev/null" | tr -d '\r')" = Download ] && break
  sleep 2
done
sleep 15
alive && pass 'the app is still running' || fail 'the app is not running'
downloader && pass 'the downloader is still running' || fail 'the downloader stopped'

# The finished files' names, on screen: scrolled once if they are further down.
: > shots/seen.xml
for go in 1 2 3 4 5 6; do
  dump && cat shots/ui.xml >> shots/seen.xml
  missing=$(while read -r name _; do grep -qF "$name" shots/seen.xml || echo "$name"; done < seed/files.txt)
  [ -z "$missing" ] && break
  [ $go -ge 3 ] && adb shell input swipe 360 1150 360 600 400
  sleep 4
done
shot home-after
[ -z "$missing" ] && pass 'Home shows the finished files by name' || {
  fail "not on screen: $(echo $missing)"
  grep -oE 'text="[^"]+"' shots/seen.xml | sort -u | head -40
}

crashes=$( { adb logcat -d -b crash; adb logcat -d | grep -A3 'FATAL EXCEPTION'; } | grep -E "Process: $PKG|>>> $PKG")
[ -z "$crashes" ] && pass 'no crash of the app in the log' || fail "the app crashed: $crashes"

adb pull $FILES/grabbit/tasks.json after/tasks.json >/dev/null || true
adb pull $FILES/grabbit/settings.json after/settings.json >/dev/null || true
python3 $HERE/upgrade_data.py check seed after/tasks.json after/settings.json || {
  failed=1; cat after/tasks.json after/settings.json 2>/dev/null
}

while read -r name path sum; do
  got=$(adb shell sha256sum "$path" </dev/null | cut -d' ' -f1)
  [ "$got" = "$sum" ] && pass "$name is there, unchanged" || fail "$name is gone or changed ($path)"
done < seed/files.txt

left=$(adb shell "ls -A $FILES/app 2>/dev/null" | tr -d '\r' | grep -vx Download)
[ -z "$left" ] && pass "the old program's files are cleared from files/app" || fail "left in files/app: $(echo $left | cut -c1-300)"
echo "files/.kivy now: $(adb shell "ls -A $FILES/.kivy 2>/dev/null" | tr -d '\r' | tr '\n' ' ')"

launchers=$(adb shell cmd package query-activities --brief -a android.intent.action.MAIN \
  -c android.intent.category.LAUNCHER -p $PKG | tr -d '\r' | grep -F "$PKG/")
count=$(echo "$launchers" | grep -c .)
[ "$count" = 1 ] && pass "one launcher icon ($(echo $launchers))" || fail "$count launcher entries: $(echo $launchers)"

[ $failed = 0 ] || stop
echo 'UPGRADE CHECK PASSED'
