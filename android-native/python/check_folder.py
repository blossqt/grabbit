"""Checks choosing the download folder on a Linux desktop, as the app asks for it.

    python3 check_folder.py

Uses check_native.py's stand-in phone, with a folder of its own in place of
/storage. Needs what that needs. Nothing outside 127.0.0.1 is touched.
"""

import json
import shutil
import sys
import threading
import traceback
from http.server import ThreadingHTTPServer

from check_native import HERE, PASSED, ROOT, SMALL, Phone, Web, check, lay_out, wait

STORAGE = ROOT / 'storage'


def check_folder(app, lib, web):
    data = ROOT / 'folder'
    films = STORAGE / 'emulated' / '0' / 'Download' / 'Films'
    default = data / 'home' / 'Downloads' / 'Grabbit'
    saved = data / 'files' / 'grabbit' / 'settings.json'
    phone = Phone(app, lib, data, GRABBIT_STORAGE=str(STORAGE))
    try:
        phone.ready()
        first = phone.ask('folder')
        check('with nothing chosen it is the default, and writable',
              first == {'chosen': '', 'actual': str(default), 'name': str(default),
                        'default': True, 'writable': True}, first)

        chosen = phone.ask('set_folder', path=str(films) + '/')
        check('a chosen folder is made, used and named for a person',
              chosen == {'chosen': str(films), 'actual': str(films), 'name': 'Download/Films',
                         'default': False, 'writable': True} and films.is_dir(), chosen)
        check('asking twice does no harm',
              phone.ask('set_folder', path=str(films)) == chosen == phone.ask('folder'))
        check('it is saved',
              json.loads(saved.read_text())['android_download_dir'] == str(films))

        task = phone.add(web + '/small.bin', as_file=True)
        wait('the download', lambda: (phone.task(task) or {}).get('finished'))
        check('a download is saved there',
              (films / 'small.bin').read_bytes() == SMALL, list(films.iterdir()))

        card = phone.ask('set_folder', path=str(STORAGE / '1A2B-3C4D' / 'Music'))
        check('an SD card is named as one', card['name'] == 'SD card/Music', card)

        for bad in ('relative/folder', '/etc', str(STORAGE), str(STORAGE) + '/a/../../b',
                    str(STORAGE) + '2/a', str(STORAGE) + '/a\0b', None, 7):
            refused = phone.line.reply('set_folder', path=bad)
            check(f'{bad!r} is refused', not refused['ok'] and refused['error'], refused)
        check('a refusal changes nothing', phone.ask('folder') == card)

        # A file where a folder should be: not writable, even for root.
        (STORAGE / 'file').write_text('')
        blocked = str(STORAGE / 'file' / 'inside')
        stuck = phone.ask('set_folder', path=blocked)
        check('a folder that cannot be written is kept, and saves go to the default',
              stuck['chosen'] == blocked and stuck['actual'] == str(default)
              and not stuck['writable'] and not stuck['default'], stuck)

        # A folder in the way of the temporary file: the save fails.
        (saved.parent / 'settings.tmp').mkdir()
        refused = phone.line.reply('set_folder', path=str(films))
        check('a save that fails is reported and undone',
              not refused['ok'] and phone.ask('folder') == stuck, refused)
        (saved.parent / 'settings.tmp').rmdir()

        back = phone.ask('set_folder', path='')
        check('the default can be had back', back == first, back)
        phone.close()
    finally:
        phone.kill()


def main() -> int:
    if not shutil.which('aria2c'):
        print('aria2c is not installed; this check needs it')
        return 2
    server = ThreadingHTTPServer(('127.0.0.1', 0), Web)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        app, lib = lay_out()
        for name in ('native_folder.py', 'native_details.py', 'native_youtube.py', 'relay.py'):
            shutil.copy(HERE / name, app / name)
        print('download folder')
        check_folder(app, lib, f'http://127.0.0.1:{server.server_address[1]}')
    except Exception:
        traceback.print_exc()
        print(f'\nFAILED after {len(PASSED)} checks; logs are in {ROOT}')
        for log in ROOT.glob('*.log'):
            print(f'--- {log.name}', log.read_text(errors='replace')[-4000:], sep='\n')
        return 1
    print(f'\nall {len(PASSED)} checks passed')
    shutil.rmtree(ROOT, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
