#!/usr/bin/env python3
"""Copy the product contracts of the genesis bundles from their own repositories.

`contracts/product_contracts.json` pins every copy. The repository that owns a
contract pins it as well, in its contract-bundle.json. `con_foundation` runs the
source that the copied DAO factory deploys.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).absolute().parent))
from foundation_contract import FOUNDATION, foundation_source  # noqa: E402

CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts"
WORKSPACE = CONTRACTS_DIR.parents[1]


def current_release(pin: dict, workspace: Path) -> tuple[dict, bytes]:
    """The pin and source of a contract as its own repository has them now."""
    bundle_path = workspace / pin["bundle"]
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    [entry] = [entry for entry in bundle["contracts"] if entry["name"] == pin["name"]]
    source = (bundle_path.parent / entry["path"]).read_bytes()
    if hashlib.sha256(source).hexdigest() != entry["sha256"]:
        raise SystemExit(f"{pin['name']} differs from the hash pinned in {bundle_path}")
    return {**pin, "version": bundle["version"], "sha256": entry["sha256"]}, source


def sync(contracts_dir: Path, workspace: Path, *, check: bool) -> list[str]:
    """Update every outdated copy, or only name them with ``check``."""
    pins_path = contracts_dir / "product_contracts.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    releases = [current_release(pin, workspace) for pin in pins]
    changes = []
    for old, (new, source) in zip(pins, releases, strict=True):
        copy = contracts_dir / f"{new['name']}.s.py"
        if old != new:
            changes.append(f"{old['name']} {old['version']} -> {new['version']}")
        elif not copy.is_file() or copy.read_bytes() != source:
            changes.append(f"{copy.name} differs from its source")
        else:
            continue
        if not check:
            copy.write_bytes(source)
    if not check and changes:
        current = [pin for pin, _ in releases]
        pins_path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return changes


def sync_foundation(contracts_dir: Path, *, check: bool) -> list[str]:
    path = contracts_dir / FOUNDATION
    source = foundation_source(contracts_dir)
    if path.exists() and path.read_text(encoding="utf-8") == source:
        return []
    if not check:
        path.write_text(source, encoding="utf-8")
    return [f"{FOUNDATION} follows the DAO factory"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Synchronize the product contracts of genesis.")
    parser.add_argument("--check", action="store_true", help="fail if a copy is outdated")
    args = parser.parse_args()
    changes = sync(CONTRACTS_DIR, WORKSPACE, check=args.check)
    changes += sync_foundation(CONTRACTS_DIR, check=args.check)
    print("\n".join(changes) or "the product contracts are current")
    return 1 if args.check and changes else 0


if __name__ == "__main__":
    raise SystemExit(main())
