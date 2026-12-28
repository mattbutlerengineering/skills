"""A folder that cannot be opened, for tests that also run as root, who
opens a chmod-000 folder anyway."""
import contextlib
import os
from pathlib import Path
from unittest import mock

ASKS = ("is_file", "is_dir", "exists")


@contextlib.contextmanager
def folder(locked, silent=False):
    """Every call that lists LOCKED or looks inside it raises
    PermissionError, as on a chmod-000 folder. With SILENT, pathlib's
    questions answer False instead, as they do from Python 3.14."""
    locked = os.path.realpath(locked)

    def text(path):  # not a file descriptor or bytes
        path = os.fspath(path) if isinstance(path, (str, os.PathLike)) else ""
        return path if isinstance(path, str) else ""

    def inside(path):
        path = text(path)
        return os.path.realpath(path).startswith(locked + os.sep) or (
            os.path.realpath(path) == locked and path.endswith(os.sep + os.curdir))

    def guard(owner, name, itself=False, says_no=False):
        real = getattr(owner, name)

        def call(path, *args, **kwargs):
            if kwargs.get("follow_symlinks") is False and os.path.islink(text(path)):
                shut = inside(os.path.join(os.path.dirname(os.path.abspath(text(path))), "link"))
            else:
                shut = inside(path)
            if shut or (itself and os.path.realpath(text(path)) == locked):
                if says_no:
                    return False
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)
        return mock.patch.object(owner, name, call)

    with contextlib.ExitStack() as stack:
        for name in ASKS:
            stack.enter_context(guard(Path, name, says_no=silent))
        for name in ("isfile", "isdir", "exists"):
            stack.enter_context(guard(os.path, name, says_no=True))
        for name in ("stat", "open", "read_text", "read_bytes"):
            stack.enter_context(guard(Path, name))
        stack.enter_context(guard(os, "stat"))
        stack.enter_context(guard(os, "scandir", itself=True))
        stack.enter_context(guard(Path, "iterdir", itself=True))
        yield


@contextlib.contextmanager
def listing(folder):
    """Listing FOLDER raises PermissionError, but what is in it can be
    reached by name, as on a chmod-111 folder."""
    folder, scandir = os.path.abspath(folder), os.scandir

    def call(path="."):
        if os.path.abspath(os.fspath(path)) == folder:
            raise PermissionError(13, "Permission denied", str(path))
        return scandir(path)
    with mock.patch.object(os, "scandir", call):
        yield


def both(path):
    """folder(PATH) as each kind of Python has it: (silent, context)."""
    return [(silent, folder(path, silent)) for silent in (False, True)]
