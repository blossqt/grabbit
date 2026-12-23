"""Lays out what the native app carries besides Kotlin: Python, the downloader and its programs.

    python3.14 android-native/tools/pack.py --abi arm64-v8a --python <unpacked python.org build>
        --launcher <compiled launcher/python.c> --tools <folder of aria2c, ffmpeg, ffprobe, qjs>

Programs and libraries go to generated/jniLibs/<abi>, because Android runs programs only from
there; everything Python reads goes into one zip in generated/assets, which the app unpacks the
first time it opens. Run it with the same Python version it packs: the code goes in compiled, so
the phone does not have to compile it.
"""

import argparse
import compileall
import hashlib
import py_compile
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent
ROOT = NATIVE.parent
OUT = NATIVE / 'generated'

# Pinned, so a build today and one next month carry the same thing.
PACKAGES = ['yt-dlp==2026.12.12', 'yt-dlp-ejs==0.9.0', 'mutagen==1.48.1', 'certifi==2026.11.20',
            'websockets==17.4']
# A program of its own under the GPL, never imported: see grabbit_mobile/bootstrap.py.
GALLERY_DL = ['gallery-dl==1.32.13', 'requests==2.34.2', 'urllib3==2.8.0', 'idna==3.20']

TOOLS = {'aria2c': 'libaria2c.so', 'ffmpeg': 'libffmpeg.so', 'ffprobe': 'libffprobe.so',
         'qjs': 'libquickjs.so'}
# The parts of Python's own library a downloader never touches.
UNUSED = ('test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'venv', 'lib2to3',
          'pydoc_data', '__phello__', '_pyrepl', 'site-packages')
UNUSED_MODULES = ('_test', 'xxlimited', 'xxsubtype', '_ctypes_test')
# The desktop's half of the shared code, left out as build/android/build_apk.sh does.
DESKTOP = ('ui', 'app.py', 'engine.py', 'associations.py', 'player.py', 'selfupdate.py')
KIVY = ('ui',)


def pip(target: Path, packages: list) -> None:
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet', '--no-deps',
                    '--only-binary=:all:', '--platform', 'any', '--implementation', 'py', '--abi', 'none',
                    '--target', str(target), *packages], check=True)
    for extra in ('bin', 'share'):
        shutil.rmtree(target / extra, ignore_errors=True)


def without(names):
    return lambda _, found: [n for n in found if n in names or n == '__pycache__']


def lay_out_python(source: Path, stage: Path) -> None:
    version = f'python{sys.version_info.major}.{sys.version_info.minor}'
    library = source / 'prefix' / 'lib' / version
    if not library.is_dir():
        sys.exit(f'error: {library} is not there: pack with the version of Python being packed')
    target = stage / 'lib' / version
    shutil.copytree(library, target, ignore=without(UNUSED))
    for module in (target / 'lib-dynload').iterdir():
        if module.name.startswith(UNUSED_MODULES):
            module.unlink()
    for folder in target.glob('config-*'):
        shutil.rmtree(folder)

    app = stage / 'app'
    shutil.copytree(NATIVE / 'python', app, ignore=lambda _, found: [
        n for n in found if n.startswith('check_') or n == '__pycache__'])
    shutil.copytree(ROOT / 'app' / 'grabbit', app / 'grabbit', ignore=without(DESKTOP))
    shutil.copytree(ROOT / 'android' / 'grabbit_mobile', app / 'grabbit_mobile', ignore=without(KIVY))
    pip(app / 'packages', PACKAGES)
    pip(app / 'gallery-dl', GALLERY_DL)


def compile_all(stage: Path) -> None:
    """Every module compiled in place of its source, never checked against it."""
    if not compileall.compile_dir(str(stage), quiet=1, force=True, legacy=True, stripdir=str(stage),
                                  invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH):
        sys.exit('error: something does not compile')
    for source in stage.rglob('*.py'):
        # native_main.py is what the app starts, by name.
        if source.name != 'native_main.py' and source.with_suffix('.pyc').exists():
            source.unlink()


def write_zip(stage: Path, target: Path) -> str:
    """The zip, the same bytes for the same files, and a digest of it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for path in sorted(p for p in stage.rglob('*') if p.is_file()):
            entry = zipfile.ZipInfo(path.relative_to(stage).as_posix(), (2020, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            out.writestr(entry, path.read_bytes())
    return hashlib.sha256(target.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--abi', required=True)
    parser.add_argument('--python', required=True, type=Path)
    parser.add_argument('--launcher', required=True, type=Path)
    parser.add_argument('--tools', required=True, type=Path)
    parser.add_argument('--strip', help='llvm-strip, for Python\'s libraries')
    options = parser.parse_args()

    shutil.rmtree(OUT, ignore_errors=True)
    libs = OUT / 'jniLibs' / options.abi
    libs.mkdir(parents=True)
    shutil.copy2(options.launcher, libs / 'libpythonbin.so')
    # OpenSSL and SQLite are there twice: under a name of Python's own, which its modules load, and
    # under the plain one, which nothing here does.
    plain = {'libcrypto.so', 'libssl.so', 'libsqlite3.so', 'libpython3.so'}
    for library in (options.python / 'prefix' / 'lib').glob('*.so'):
        if not library.is_symlink() and library.name not in plain:
            shutil.copy2(library, libs / library.name)
    for name, packed in TOOLS.items():
        tool = options.tools / name
        if tool.is_file():
            shutil.copy2(tool, libs / packed)
        elif options.abi == 'arm64-v8a':
            sys.exit(f'error: {tool} is missing')
        else:
            print(f'   without {name}: only the emulator build may be')

    stage = OUT / 'stage'
    lay_out_python(options.python, stage)
    compile_all(stage)
    if options.strip:
        for library in [*libs.glob('lib*.so'), *stage.rglob('*.so')]:
            subprocess.run([options.strip, '--strip-unneeded', str(library)], check=True)
    assets = OUT / 'assets'
    digest = write_zip(stage, assets / 'python.zip')
    with zipfile.ZipFile(assets / 'python.zip') as packed:
        sizes = {}
        for entry in packed.infolist():
            part = '/'.join(entry.filename.split('/')[:3])
            sizes[part] = sizes.get(part, 0) + entry.compress_size
        for part, size in sorted(sizes.items(), key=lambda pair: -pair[1])[:14]:
            print(f'   {size / 1e6:6.1f} MB  of python.zip is {part}')
    (assets / 'python.version').write_text(digest)
    shutil.rmtree(stage)
    for path in sorted(p for p in OUT.rglob('*') if p.is_file()):
        print(f'   {path.stat().st_size / 1e6:6.1f} MB  {path.relative_to(OUT)}')


if __name__ == '__main__':
    main()
