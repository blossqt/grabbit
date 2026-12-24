"""Where downloads are saved - PROTOCOL.md."""

import os
from pathlib import Path

from grabbit_mobile import paths

OPS = ('folder', 'set_folder')

# Where Android mounts shared storage and SD cards. The check points it elsewhere.
STORAGE = os.environ.get('GRABBIT_STORAGE') or '/storage'


def answer(host, op: str, request: dict):
    if op == 'set_folder':
        return set_folder(host, request.get('path'))
    if op == 'folder':
        # One at a time: two write probes of the same folder can trip each other up.
        with host._choosing:
            return describe(host.settings)
    raise ValueError(f'There is no question {op!r}')


def default_folder() -> str:
    """What paths.downloads_dir() tries first; it says only what it settled on."""
    if paths.ON_ANDROID:
        return '/storage/emulated/0/Download/Grabbit'
    return str(Path.home() / 'Downloads' / 'Grabbit')


def friendly(path: str) -> str:
    """As a person would say it (the Kivy app's friendly_folder)."""
    phone = STORAGE + '/emulated/0'
    if path == phone:
        return 'Phone storage'
    if path.startswith(phone + '/'):
        return path[len(phone) + 1:]
    if path.startswith(STORAGE + '/'):
        inside = path[len(STORAGE) + 1:].partition('/')[2]
        return 'SD card/' + inside if inside else 'SD card'
    return path


def describe(settings) -> dict:
    chosen = getattr(settings, 'android_download_dir', '') or ''
    actual = str(paths.chosen_downloads_dir(chosen))
    wanted = os.path.normpath(chosen) if chosen else default_folder()
    return {'chosen': chosen, 'actual': actual, 'name': friendly(actual),
            'default': not chosen, 'writable': actual == wanted}


def checked(path) -> str:
    """The folder as it is saved; '' is the default."""
    if path == '':
        return ''
    if isinstance(path, str) and '\0' not in path and '..' not in path.split('/'):
        clean = os.path.normpath(path)
        if clean.startswith(STORAGE + '/'):
            return clean
    raise ValueError('Choose a folder on the phone or its SD card')


def set_folder(host, path) -> dict:
    new = checked(path)
    # As NativeHost.set_preference: one save at a time, and nothing kept that was not saved.
    with host._choosing:
        old = host.settings.android_download_dir
        host.settings.android_download_dir = new
        try:
            host.settings.save()
        except OSError as exc:
            host.settings.android_download_dir = old
            raise ValueError('The folder could not be saved') from exc
        with host.engine._lock:
            host.engine.apply_settings(host.settings)
        return describe(host.settings)
