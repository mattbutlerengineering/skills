"""A folder that cannot be opened, for tests that also run as root, who
opens a chmod-000 folder anyway."""
import contextlib
import os
from pathlib import Path
from unittest import mock


@contextlib.contextmanager
def folder(locked):
    """Every pathlib call on what LOCKED holds, or that lists it, raises
    PermissionError, as Python 3.13 and earlier do on a chmod-000 folder."""
    locked = Path(os.path.abspath(locked))

    def guard(name, itself=False):
        real = getattr(Path, name)

        def call(self, *args, **kwargs):
            path = Path(os.path.abspath(self))
            if locked in path.parents or (itself and path == locked):
                raise PermissionError(13, "Permission denied", str(self))
            return real(self, *args, **kwargs)
        return mock.patch.object(Path, name, call)

    with contextlib.ExitStack() as stack:
        for name in ("is_file", "is_dir", "exists", "stat", "open", "read_text", "read_bytes"):
            stack.enter_context(guard(name))
        stack.enter_context(guard("iterdir", itself=True))
        yield
