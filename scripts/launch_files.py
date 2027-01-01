"""Publish regular launch files durably. Reject incomplete sets after a crash."""

import fcntl
import json
import os
import shutil
import stat
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path

MARKER = ".xian-launch-write"


def _sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _create_directory(directory: Path) -> None:
    if not directory.exists():
        _create_directory(directory.parent)
        directory.mkdir(exist_ok=True)
        _sync_directory(directory.parent)


@contextmanager
def _reserve(directory: Path, lock: int):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, lock | fcntl.LOCK_NB)
        staging = directory / MARKER
        if os.path.lexists(staging):
            raise FileExistsError(
                f"unfinished launch write at {staging}. Preserve it and regenerate in a clean directory"
            )
        yield
    finally:
        os.close(fd)


@contextmanager
def read_launch_files(*directories: Path):
    """Hold a consistent view across reads, including the marker check."""
    with ExitStack() as stack:
        for directory in set(directories):
            stack.enter_context(_reserve(directory, fcntl.LOCK_SH))
        yield


@contextmanager
def update_launch_files(directory: Path):
    """Keep the same exclusive lock across a read, modification and publication."""
    _create_directory(directory)
    with _reserve(directory, fcntl.LOCK_EX):
        yield partial(_publish, directory)


def _backup(path: Path, staged: Path) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise OSError(f"expected a regular launch file: {path}")
    staged.chmod(stat.S_IMODE(mode))
    previous = staged.with_suffix(".previous")
    try:
        previous.hardlink_to(path)
    except OSError:
        shutil.copy2(path, previous)
    with previous.open("rb") as source:
        os.fsync(source.fileno())


def _stage(path: Path, staged: Path, document: dict | bytes, default=None) -> None:
    binary = isinstance(document, bytes)
    with staged.open("xb" if binary else "x", encoding=None if binary else "utf-8") as target:
        if binary:
            target.write(document)
        else:
            json.dump(document, target, indent=2, default=default)
            target.write("\n")
        target.flush()
        _backup(path, staged)
        os.fsync(target.fileno())


def _restore(directory: Path, attempted: list[Path]) -> None:
    for path in reversed(attempted):
        staged = directory / path.name
        if staged.exists():
            continue  # The replacement never happened.
        previous = staged.with_suffix(".previous")
        if previous.exists():
            previous.replace(path)
        else:
            path.unlink()


def _finish(directory: Path, staging: Path) -> None:
    # Never remove the marker until every replacement or rollback is durable.
    _sync_directory(directory)
    shutil.rmtree(staging)
    _sync_directory(directory)


def _publish(directory: Path, documents: dict, *, default=None, review=None) -> None:
    staging = directory / MARKER
    staging.mkdir(mode=0o700)
    attempted = []
    try:
        _sync_directory(directory)  # Make the marker durable before any replacement.
        outputs = [directory / f"{name}.json" for name in documents]
        for path in outputs:
            _stage(path, staging / path.name, documents[path.stem], default)
        if review:
            path = directory / review.manifest
            _stage(path, staging / path.name, review.hashes(staging))
            outputs.append(path)
        _sync_directory(staging)
        for path in outputs:
            # Record intent first in case an interrupt follows the rename.
            attempted.append(path)
            (staging / path.name).replace(path)
    except BaseException:
        # If restoration itself fails, leave the backups for manual recovery.
        _restore(staging, attempted)
        _finish(directory, staging)
        raise
    _finish(directory, staging)


def publish_documents(directory: Path, documents: dict, *, default=None, review=None) -> None:
    with update_launch_files(directory) as publish:
        publish(documents, default=default, review=review)
