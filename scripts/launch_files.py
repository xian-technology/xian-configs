"""Publish related launch documents together, with rollback on write errors."""

import json
import shutil
import stat
from pathlib import Path


def _stage(path: Path, staged: Path, document: dict, default) -> None:
    with staged.open("x", encoding="utf-8") as target:
        json.dump(document, target, indent=2, default=default)
        target.write("\n")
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


def publish_documents(directory: Path, documents: dict[str, dict], *, default=None) -> None:
    """Reserve one writer and finish every file before changing any destination."""
    directory.mkdir(parents=True, exist_ok=True)
    staging = directory / ".xian-launch-write"
    outputs = {directory / f"{name}.json": document for name, document in documents.items()}
    staging.mkdir(mode=0o700)
    attempted = []
    try:
        for path, document in outputs.items():
            _stage(path, staging / path.name, document, default)
        for path in outputs:
            # Record intent first in case an interrupt follows the rename.
            attempted.append(path)
            (staging / path.name).replace(path)
    except BaseException:
        # If restoration itself fails, leave the backups for manual recovery.
        _restore(staging, attempted)
        shutil.rmtree(staging)
        raise
    shutil.rmtree(staging)
