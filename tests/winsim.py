"""Windows keeps an open file: it cannot be removed or renamed. Made so here, inside
locked(), where open files can be listed (/proc); on Windows it already is so."""
import contextlib
import errno
import os
import shutil
from unittest import mock


def _is_open(path) -> bool:
    path = os.path.realpath(path)
    for handle in os.listdir('/proc/self/fd'):
        try:
            if os.readlink('/proc/self/fd/' + handle) == path:
                return True
        except OSError:
            pass
    return False


def _guarded(real):
    def guard(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and os.path.isfile(path) and _is_open(path):
            raise PermissionError(errno.EACCES, 'in use', str(path))
        return real(path, *args, **kwargs)
    return guard


@contextlib.contextmanager
def locked():
    if os.name == 'nt' or not os.path.isdir('/proc/self/fd'):
        yield
        return
    with contextlib.ExitStack() as stack:
        for name in ('remove', 'unlink', 'replace', 'rename'):
            stack.enter_context(mock.patch.object(os, name, _guarded(getattr(os, name))))
        # rmtree by folder handles would hand the guard bare names.
        stack.enter_context(mock.patch.object(shutil, '_use_fd_functions', False, create=True))
        if hasattr(shutil, '_rmtree_impl'):
            stack.enter_context(mock.patch.object(shutil, '_rmtree_impl', shutil._rmtree_unsafe))
        yield
