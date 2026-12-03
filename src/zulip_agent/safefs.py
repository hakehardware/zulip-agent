"""Files and folders opened by descriptor, never through a link, and checked as the user's own."""

from __future__ import annotations

import os
import secrets
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress

from zulip_agent.errors import Refused

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
DIRECTORY = getattr(os, "O_DIRECTORY", 0)
NONBLOCK = getattr(os, "O_NONBLOCK", 0)


def check_fd(fd: int, what: str, *, want_dir: bool) -> None:
    """Refuse unless it is a folder (or ordinary file) of this user's, mode 700 (or 600)."""
    st = os.fstat(fd)
    if want_dir and not stat.S_ISDIR(st.st_mode):
        raise Refused(f"{what} is not a folder")
    if not want_dir and not stat.S_ISREG(st.st_mode):
        raise Refused(f"{what} is not an ordinary file")
    if st.st_uid != os.getuid():
        raise Refused(f"{what} belongs to someone else")
    want = 0o700 if want_dir else 0o600
    if stat.S_IMODE(st.st_mode) != want:
        raise Refused(f"{what} has mode {stat.S_IMODE(st.st_mode):o}; it must be {want:o}")


def open_dir(path: str, what: str, *, dir_fd: int | None = None, create: bool = False) -> int:
    """Open a folder without following a link at its last step, and check it."""
    flags = os.O_RDONLY | DIRECTORY | NOFOLLOW
    try:
        fd = os.open(path, flags, dir_fd=dir_fd)
    except FileNotFoundError:
        if not create:
            raise Refused(f"{what} doesn't exist: {path}") from None
        os.mkdir(path, 0o700, dir_fd=dir_fd)
        fd = os.open(path, flags, dir_fd=dir_fd)
    except OSError as e:
        raise Refused(f"can't open {what} ({e.strerror}); a link isn't allowed: {path}") from None
    try:
        check_fd(fd, what, want_dir=True)
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def opened_dir(path: str, what: str, *, dir_fd: int | None = None, create: bool = False) -> Iterator[int]:
    fd = open_dir(path, what, dir_fd=dir_fd, create=create)
    try:
        yield fd
    finally:
        os.close(fd)


def open_file_below(root_fd: int, steps: list[str]) -> int:
    """Walk down from a checked folder, following no link at any step, and open the file."""
    fd = os.dup(root_fd)
    try:
        for step in steps[:-1]:
            try:
                next_fd = os.open(step, os.O_RDONLY | DIRECTORY | NOFOLLOW, dir_fd=fd)
            except OSError:
                raise Refused(f"{step!r} isn't a plain folder; links aren't followed") from None
            os.close(fd)
            fd = next_fd
        try:
            return os.open(steps[-1], os.O_RDONLY | NOFOLLOW | NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            raise Refused(f"no such file: {'/'.join(steps)}") from None
        except OSError:
            raise Refused("can't open that file; links aren't followed") from None
    finally:
        os.close(fd)


def steps_below(root: str, path: str) -> list[str]:
    """The steps from root down to path, or refuse if path isn't inside root."""
    target = os.path.abspath(os.path.expanduser(path))
    for base in (root, os.path.realpath(root)):
        rel = os.path.relpath(target, base)
        if rel in (".", "..") or rel.startswith(".." + os.sep):
            continue
        steps = rel.split(os.sep)
        if all(s not in ("", ".", "..") for s in steps):
            return steps
    raise Refused(f"only files inside {root} can be used; copy the file there first")


def write_all(fd: int, data: bytes) -> None:
    """Write every byte, however many calls that takes."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("nothing was written")
        view = view[written:]


def write_new_file(dir_fd: int, prefix: str, write: Callable[[int], object]) -> str:
    """Create a fresh mode-600 file in a checked folder and let `write` fill it; return its name."""
    name = f"{prefix}{secrets.token_hex(8)}"
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        write(fd)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        remove_quietly(name, dir_fd)
        raise
    os.close(fd)
    return name


def link_without_overwriting(dir_fd: int, temp: str, stem: str, ext: str) -> str:
    """Give a finished temporary file its name, adding -1, -2... rather than overwrite anything."""
    for n in range(1000):
        name = f"{stem}-{n}{ext}" if n else f"{stem}{ext}"
        try:
            os.link(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
            return name
        except FileExistsError:
            continue
    raise Refused("too many files with that name already")


def remove_quietly(name: str, dir_fd: int) -> None:
    with suppress(FileNotFoundError):
        os.unlink(name, dir_fd=dir_fd)
