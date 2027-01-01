"""Bind a launch review to the exact public files it produced."""

import hashlib
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from mainnet_allocations import read_unique_json


def _regular(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise ValueError(f"expected a regular launch file: {path}")
    return True


def regular_file(path: Path) -> Path:
    if not _regular(path):
        raise ValueError(f"missing reviewed launch file: {path}")
    return path


def digest(path: Path) -> str:
    with regular_file(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_files(
    directory: Path, hashes: dict, files: tuple[str, ...], known: dict | None = None
) -> None:
    for name in files:
        path = directory / name
        actual = known[name] if known and name in known else digest(path)
        if actual != hashes[name]:
            raise ValueError(f"SHA-256 mismatch for {path}")


@dataclass(frozen=True)
class Review:
    manifest: str
    files: tuple[str, ...]

    def hashes(self, directory: Path) -> dict[str, str]:
        return {name: digest(directory / name) for name in self.files}

    def verify(self, directory: Path, *, required=False, files=None, known=None) -> dict | None:
        path = directory / self.manifest
        if not _regular(path):
            if required:
                raise ValueError(f"missing launch checksums: {path}")
            return None  # A historical set without checksums.
        hashes = read_unique_json(path)
        self._validate(hashes, path)
        verify_files(directory, hashes, files or self.files, known)
        return hashes

    def _validate(self, hashes, path: Path) -> None:
        if not isinstance(hashes, dict) or hashes.keys() != set(self.files):
            raise ValueError(f"unexpected launch files in {path}")
        for value in hashes.values():
            if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
                raise ValueError(f"invalid SHA-256 in {path}")


GENESIS_INPUTS = ("mainnet_allocations.json", "mainnet_account_registry.json")
SNAPSHOT = Review("snapshot.sha256.json", ("snapshot.json", "snapshot_report.json"))
CUTOVER = Review("cutover.sha256.json", (*GENESIS_INPUTS, "usdc_balances.json", "report.json"))


def read_cutover(directory: Path) -> tuple[dict[str, bytes], dict]:
    """Keep the exact two reviewed inputs for installation. Stream the reports."""
    pair = {name: regular_file(directory / name).read_bytes() for name in GENESIS_INPUTS}
    known = {name: hashlib.sha256(raw).hexdigest() for name, raw in pair.items()}
    return pair, CUTOVER.verify(directory, required=True, known=known)
