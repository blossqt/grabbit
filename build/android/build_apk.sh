#!/usr/bin/env bash
# Builds the Grabbit APK with python-for-android.
#
#   bash build/android/build_apk.sh            (inside WSL)
#
# Everything the app needs has already been cross-compiled by build_aria2.sh
# and build_tools.sh and sits in vendor/android. This script assembles the
# Python side, hands the binaries to p4a as native libraries, and builds.
#
# The binaries travel as lib*.so on purpose: Android 10 and later refuse to
# execute anything from an app's data directory, but the native library
# directory stays executable. Dropping them into p4a's libs collection is all
# it takes - the bootstrap copies that folder into the APK.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ANDROID_ROOT="${ANDROID_HOME:-$HOME/android}"
VENV="${P4A_VENV:-$ANDROID_ROOT/p4a-venv}"
STORAGE="$ANDROID_ROOT/p4a-build"
VENDOR="$ROOT/vendor/android"
APPDIR="$ANDROID_ROOT/apk-src"
OUTDIR="$ROOT/dist/android"

DIST=grabbit
PKG=com.grabbit.downloader
NAME=Grabbit
# The version this commit carries (app/grabbit/version.py). An APK is only built when the phone
# app changed, so it is the release's own number then; releases between carry it unchanged.
VERSION="${GRABBIT_VERSION:-$(sed -n "s/^APP_VERSION = '\(.*\)'/\1/p" "$ROOT/app/grabbit/version.py")}"
ARCH=arm64-v8a
# shellcheck source=versions.sh
source "$HERE/versions.sh"
API="$P4A_API"
MINSDK="${MIN_SDK:-24}"
# yt-dlp-ejs carries the JavaScript that QuickJS runs for YouTube's challenges;
# without it a JS runtime on its own gets nowhere. mutagen is how yt-dlp writes
# cover art into an M4A, an Opus or a FLAC - without it, those are saved with
# none - and the desktop carries it too (THIRD-PARTY-NOTICES.md).
#
# build/android/recipes holds one local recipe, which takes requests out of
# Kivy's optional dependencies; the file explains why it has to.
REQUIREMENTS='python3,kivy,android,pyjnius,yt-dlp,yt-dlp-ejs,mutagen,certifi,websockets'

say() { printf '\n>> %s\n' "$*"; }

# ------------------------------------------------------- what we ship
for tool in aria2c ffmpeg ffprobe qjs; do
  [ -f "$VENDOR/$tool" ] || {
    echo "error: vendor/android/$tool is missing - run build_aria2.sh and build_tools.sh first" >&2
    exit 1; }
done

[ -d "$VENV" ] || { echo "error: no p4a environment - run build/android/setup_p4a.sh first" >&2; exit 1; }
# shellcheck disable=SC1091
source "$VENV/bin/activate"

# p4a's own "android" recipe cythonises itself but never says so, and modern
# pip builds each wheel in an isolated environment that therefore has no
# Cython. Declaring the dependency is the whole fix; it is written next to the
# recipe so a p4a upgrade simply replaces it.
RECIPE_SRC="$(python -c 'import os, pythonforandroid as p; print(os.path.join(os.path.dirname(p.__file__), "recipes", "android", "src"))')"
if [ -d "$RECIPE_SRC" ] && [ ! -f "$RECIPE_SRC/pyproject.toml" ]; then
  say 'declaring Cython for p4a android recipe'
  cat > "$RECIPE_SRC/pyproject.toml" <<'TOML'
[build-system]
requires = ["setuptools>=58.0.0", "wheel", "Cython>=3.0"]
build-backend = "setuptools.build_meta"
TOML
fi

# ------------------------------------------------------- SDK and NDK
export ANDROID_HOME="$ANDROID_ROOT"
export ANDROID_SDK_ROOT="$ANDROID_ROOT"
# fetch_sdk.sh has normally installed these already; this is for a machine
# where it ran before it did.
install_p4a_sdk "$ANDROID_ROOT"

NDK="$(ls -d "$ANDROID_ROOT"/ndk/28.* 2>/dev/null | sort -V | tail -1 || true)"
[ -n "$NDK" ] || NDK="${ANDROID_NDK_HOME:-$(ls -d "$ANDROID_ROOT"/android-ndk-r* | sort -V | tail -1)}"
say "NDK: $NDK"

# --------------------------------------------------- assemble the app
say 'assembling the Python side'
rm -rf "$APPDIR"
mkdir -p "$APPDIR/shared"
cp "$ROOT/android/main.py" "$APPDIR/main.py"
cp "$ROOT/android/service.py" "$APPDIR/service.py"
cp -r "$ROOT/android/grabbit_mobile" "$APPDIR/grabbit_mobile"
cp -r "$ROOT/app/grabbit" "$APPDIR/shared/grabbit"
# The desktop front-end has no place on a phone: it is Qt, and nothing here
# imports it. The engine module is the Qt orchestration; the phone has its own.
# (The workflow's push paths and ANDROID_INPUTS in build/release.py leave out the same files.)
rm -rf "$APPDIR/shared/grabbit/ui" \
       "$APPDIR/shared/grabbit/app.py" \
       "$APPDIR/shared/grabbit/engine.py" \
       "$APPDIR/shared/grabbit/associations.py" \
       "$APPDIR/shared/grabbit/player.py" \
       "$APPDIR/shared/grabbit/selfupdate.py"
find "$APPDIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$APPDIR" -name '*.pyc' -delete

# gallery-dl, for the photo posts yt-dlp leaves behind - X's, for one. It is a
# separate program under the GPL and is kept at arm's length, as on Windows: a
# folder of its own, off the app's import path, run as its own process with the
# APK's Python (grabbit_mobile/bootstrap.py), never imported. It needs
# requests, which needs urllib3 and idna; certifi is in the APK already.
# requests does without a character-set detector, which is as well:
# charset-normalizer is the package p4a cannot install (see recipes/kivy).
say 'adding gallery-dl'
python -m pip install --quiet --no-deps --only-binary=:all: --target "$APPDIR/gallery-dl" \
  gallery-dl==1.32.13 requests==2.34.2 urllib3==2.8.0 idna==3.20
rm -rf "$APPDIR/gallery-dl/bin" "$APPDIR/gallery-dl/share"

python - "$APPDIR" <<'PY'
import compileall, sys
# Fail early and loudly on a syntax error rather than in the middle of gradle.
if not compileall.compile_dir(sys.argv[1], quiet=1, force=True):
    sys.exit('error: the app source does not compile')
PY
find "$APPDIR" -name '__pycache__' -type d -prune -exec rm -rf {} +

# ------------------------------------- hand the binaries to p4a as libs
# Two places, for the two reasons given at each of them below.
say 'placing native tools where p4a will package them'
place_tools() {   # place_tools <directory>
  mkdir -p "$1"
  cp "$VENDOR/aria2c"  "$1/libaria2c.so"
  cp "$VENDOR/ffmpeg"  "$1/libffmpeg.so"
  cp "$VENDOR/ffprobe" "$1/libffprobe.so"
  cp "$VENDOR/qjs"     "$1/libquickjs.so"
  chmod 755 "$1"/lib*.so
  echo "   $1"
}

# The collection is where p4a gathers libraries as it assembles a
# distribution, so it has to exist before the build - including on a machine
# that has never built this app, where nothing has created it yet.
place_tools "$STORAGE/build/libs_collections/$DIST/$ARCH"

# And the distribution's own libs directory, when there is one. p4a assembles
# a distribution once and every later build repackages what is already in it,
# so a rebuilt binary copied only into the collection would never reach the
# APK. There is no distribution to write to on a first build; the line above
# covers that one.
if [ -d "$STORAGE/dists/$DIST" ]; then
  place_tools "$STORAGE/dists/$DIST/libs/$ARCH"
fi

# ------------------------------------------------------------- build
# p4a installs the pure-Python requirements through a throwaway venv, but keeps
# it between runs and upgrades pip inside it every time. A run that fails
# mid-upgrade leaves a pip that cannot import itself, and every later build
# dies there instead of where the real problem was.
rm -rf "$STORAGE/build/venv"

# RestartReceiver (java/) starts unfinished downloads again after the phone
# restarts; FileShare hands finished downloads to other apps, to open and to
# share. p4a has no switch for either, so they are written into the manifest
# template: p4a's own, which a first build copies, and the copy in the
# distribution, which every later build renders from. Each goes in by itself,
# as a template may already have the other. The checks at the end confirm
# they arrived.
say 'declaring the restart receiver and the file provider'
python - "$STORAGE/dists/$DIST" <<'PY'
import glob, os, sys
import pythonforandroid
ENTRIES = {
    'RestartReceiver': """        <receiver android:name="com.grabbit.downloader.RestartReceiver"
                  android:exported="false">
            <intent-filter>
                <action android:name="android.intent.action.BOOT_COMPLETED" />
            </intent-filter>
        </receiver>
""",
    'FileShare': """        <provider android:name="com.grabbit.downloader.FileShare"
                  android:authorities="com.grabbit.downloader.files"
                  android:exported="false"
                  android:grantUriPermissions="true" />
""",
}
roots = [os.path.join(os.path.dirname(pythonforandroid.__file__), 'bootstraps'), sys.argv[1]]
for root in roots:
    for path in glob.glob(os.path.join(root, '**', 'AndroidManifest.tmpl.xml'), recursive=True):
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
        missing = [name for name in ENTRIES if name not in text]
        if not missing or '</application>' not in text:
            continue
        added = ''.join(ENTRIES[name] for name in missing)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('</application>', added + '    </application>', 1))
        print(f'   {path}: {", ".join(missing)}')
PY

mkdir -p "$OUTDIR"
cd "$OUTDIR"
# The downloads run in a process of their own, so that closing the window -
# swiping Grabbit away included - leaves them running: --service makes
# ServiceEngine, a Python interpreter in the ":service_engine" process running
# service.py, out of DownloadService (java/, --service-class-name), which keeps
# it in the foreground while anything downloads or seeds. Sticky, so that
# removing the app's task does not stop it. specialUse, because dataSync - the
# obvious type - gets six hours a day from Android 15 on, and Android 14 and
# later refuse a foreground service declared without a type at all; the check
# at the end confirms it landed. It replaced --wakelock, which kept the screen
# on at full brightness while the app was open and did nothing once it was not.
#
# --display-cutout=shortEdges lets the app draw beside the camera cutout at all
# times. Without it Android may stop doing so whenever the system bars change -
# as they do when the keyboard opens - and shift everything down, leaving a
# black strip where the app was. The app keeps its own content clear of the
# cutout (safe_insets in grabbit_mobile/bootstrap.py).
say 'building the APK (first run compiles CPython, SDL and Kivy - expect a wait)'
p4a apk \
  --private "$APPDIR" \
  --package="$PKG" \
  --name="$NAME" \
  --version="$VERSION" \
  --bootstrap=sdl2 \
  --requirements="$REQUIREMENTS" \
  --local-recipes="$HERE/recipes" \
  --arch="$ARCH" \
  --dist-name="$DIST" \
  --storage-dir="$STORAGE" \
  --sdk-dir="$ANDROID_ROOT" \
  --ndk-dir="$NDK" \
  --android-api="$API" \
  --ndk-api="$MINSDK" \
  --minsdk="$MINSDK" \
  --orientation=portrait \
  --display-cutout=shortEdges \
  --activity-launch-mode=singleTask \
  --intent-filters="$HERE/intent_filters.xml" \
  --add-source="$HERE/java" \
  --service=engine:service.py:sticky:foregroundServiceType=specialUse \
  --service-class-name=com.grabbit.downloader.DownloadService \
  --icon="$HERE/icon.png" \
  --presplash="$HERE/presplash.png" \
  --presplash-color='#17171c' \
  --enable-androidx \
  --permission=android.permission.INTERNET \
  --permission=android.permission.ACCESS_NETWORK_STATE \
  --permission=android.permission.READ_EXTERNAL_STORAGE \
  --permission=android.permission.WRITE_EXTERNAL_STORAGE \
  --permission=android.permission.MANAGE_EXTERNAL_STORAGE \
  --permission=android.permission.POST_NOTIFICATIONS \
  --permission=android.permission.FOREGROUND_SERVICE \
  --permission=android.permission.FOREGROUND_SERVICE_SPECIAL_USE \
  --permission=android.permission.WAKE_LOCK \
  --permission=android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS \
  --permission=android.permission.RECEIVE_BOOT_COMPLETED \
  --permission=android.permission.REQUEST_INSTALL_PACKAGES

say 'result'
ls -lh "$OUTDIR"/*.apk

# Everything above is in aid of getting four files into one directory inside
# the APK, and when that quietly does not happen the app still installs and
# still starts - it just cannot download anything. Look inside and say so now.
APK="$(ls -t "$OUTDIR"/*.apk | head -1)"
say "checking $(basename "$APK") carries the engine"
for lib in libaria2c.so libffmpeg.so libffprobe.so libquickjs.so; do
  unzip -l "$APK" | grep -q "lib/$ARCH/$lib" \
    || { echo "error: $lib is missing from the APK" >&2; exit 1; }
  echo "   $lib"
done

# The same for the downloader's service - compiled in, and declared in a process
# of its own with the type Android 14 insists on (see --service above) - and for
# gallery-dl. grep -c rather than -q: -q stops reading at the first match, and
# under pipefail the writer's broken pipe would fail the check it just passed.
TOOLS="$ANDROID_ROOT/build-tools/$P4A_BUILD_TOOLS"
for class in DownloadService ServiceEngine RestartReceiver FileShare Touch Screen Look Incoming; do
  "$TOOLS/dexdump" "$APK" 2>/dev/null | grep -c "Lcom/grabbit/downloader/$class;" > /dev/null \
    || { echo "error: $class is not compiled into the APK" >&2; exit 1; }
done
MANIFEST="$("$TOOLS/aapt2" dump xmltree --file AndroidManifest.xml "$APK")"
echo "$MANIFEST" | grep -A6 'com.grabbit.downloader.ServiceEngine' | grep -c 'foregroundServiceType' > /dev/null \
  || { echo "error: the manifest does not give ServiceEngine a foreground type" >&2; exit 1; }
echo "$MANIFEST" | grep -A6 'com.grabbit.downloader.ServiceEngine' | grep -c ':service_engine' > /dev/null \
  || { echo "error: the manifest does not give ServiceEngine a process of its own" >&2; exit 1; }
echo "   ServiceEngine, in a process of its own"
echo "$MANIFEST" | grep -A8 'com.grabbit.downloader.RestartReceiver' | grep -c 'BOOT_COMPLETED' > /dev/null \
  || { echo "error: the manifest does not declare RestartReceiver for the phone restarting" >&2; exit 1; }
echo "   RestartReceiver"
echo "$MANIFEST" | grep -A6 'com.grabbit.downloader.FileShare' | grep -c 'com.grabbit.downloader.files' > /dev/null \
  || { echo "error: the manifest does not declare FileShare, which opening and sharing downloads need" >&2; exit 1; }
echo "   FileShare"
echo "$MANIFEST" | grep -c 'application/x-bittorrent' > /dev/null \
  || { echo "error: the manifest does not claim .torrent files, so tapping one would not offer Grabbit" >&2; exit 1; }
echo "   .torrent files"
PRIVATE="$(mktemp)"
unzip -p "$APK" assets/private.tar > "$PRIVATE"
LISTING="$(tar -tf "$PRIVATE")"
rm -f "$PRIVATE"
echo "$LISTING" | grep -c 'service.pyc*$' > /dev/null \
  || { echo "error: service.py is missing from the APK" >&2; exit 1; }
echo "   service.py"
echo "$LISTING" | grep -c 'gallery-dl/gallery_dl/__main__' > /dev/null \
  || { echo "error: gallery-dl is missing from the APK" >&2; exit 1; }
echo "   gallery-dl"

# The app's own pictures. It starts without one and only draws nothing where it
# belongs, so each is looked for by its path inside the app: the ones git tracks
# and any others in the source folder. p4a may put a ./ before a name.
PNGS="$({ git -C "$ROOT/android" ls-files -- '*.png' 2>/dev/null || true
          cd "$ROOT/android" && find grabbit_mobile -name '*.png'; } | sort -u)"
[ -n "$PNGS" ] || { echo "error: no phone PNGs found in the source to check the APK against" >&2; exit 1; }
for png in $PNGS; do
  echo "$LISTING" | sed 's|^\./||' | grep -cxF "$png" > /dev/null \
    || { echo "error: $png is missing from the APK" >&2; exit 1; }
  echo "   $png"
done
