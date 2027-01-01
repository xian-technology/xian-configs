#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).absolute().parent))
from launch_checksums import (  # noqa: E402
    CUTOVER,
    GENESIS_INPUTS,
    read_cutover,
    verify_files,
)
from launch_files import read_launch_files, update_launch_files  # noqa: E402
from mainnet_allocations import (  # noqa: E402
    allocation_balances,
    allocation_total,
    launch_contract,
    load_allocation_balances,
    read_unique_json,
    require_public_records,
    require_supply,
    same_json,
    unique_object,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ALLOCATIONS_PATH = REPO_ROOT / "contracts" / "mainnet_allocations.json"
# Written by cutover_allocations.py. Without it the bundle keeps its registry.
REGISTRY_PATH = REPO_ROOT / "contracts" / "mainnet_account_registry.json"
BUNDLE_PATH = REPO_ROOT / "contracts" / "contracts_mainnet.json"


def currency_contract(bundle: dict[str, Any]) -> dict[str, Any]:
    return launch_contract(bundle, "currency")


def expected_bundle_payload(
    bundle: dict[str, Any], balances: dict[str, str], registry: bytes | None = None
) -> dict[str, Any]:
    expected = json.loads(json.dumps(bundle))
    currency = currency_contract(expected)
    constructor_args = currency.get("constructor_args")
    if constructor_args is None:
        constructor_args = {}
        currency["constructor_args"] = constructor_args
    if not isinstance(constructor_args, dict):
        raise ValueError("currency constructor_args must be an object")
    constructor_args["initial_balances"] = balances
    if registry is not None:
        expected["account_registry"] = json.loads(
            registry.decode("utf-8"), object_pairs_hook=unique_object
        )
    elif REGISTRY_PATH.exists():
        expected["account_registry"] = read_unique_json(REGISTRY_PATH)
    if "account_registry" in expected:
        accounts = expected["account_registry"]
        require_public_records(accounts.get("records") if isinstance(accounts, dict) else None)
    return expected


def _review_directory(value: str) -> Path:
    if not value.strip():
        raise argparse.ArgumentTypeError("provide a reviewed cutover directory")
    return Path(value)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Synchronize contracts_mainnet.json from mainnet_allocations.json."
    )
    parser.add_argument("--check", action="store_true", help="fail if the bundle is stale")
    parser.add_argument(
        "--cutover-dir",
        type=_review_directory,
        help="verify the complete cutover and install its inputs, or check the installed copies",
    )
    args = parser.parse_args()
    destination = BUNDLE_PATH.parent
    source = args.cutover_dir
    access = read_launch_files if args.check else update_launch_files
    with access(destination) as publish:
        if source is not None and not source.samefile(destination):
            with read_launch_files(source):
                return _sync(source, publish)
        return _sync(source, publish)


def _inputs(source: Path | None, *, check: bool):
    destination = BUNDLE_PATH.parent
    if source is None:
        CUTOVER.verify(destination, files=GENESIS_INPUTS)
        return load_allocation_balances(ALLOCATIONS_PATH), {}
    pair, hashes = read_cutover(source)
    if check:
        installed = CUTOVER.verify(destination, files=GENESIS_INPUTS)
        if installed is None:
            verify_files(destination, hashes, GENESIS_INPUTS)
        elif installed != hashes:
            raise ValueError(f"{CUTOVER.manifest} does not match the reviewed cutover")
    allocation = json.loads(
        pair[ALLOCATIONS_PATH.name].decode("utf-8"), object_pairs_hook=unique_object
    )
    documents = {Path(name).stem: raw for name, raw in pair.items()}
    documents[Path(CUTOVER.manifest).stem] = hashes
    return allocation_balances(allocation, source / ALLOCATIONS_PATH.name), documents


def _sync(source: Path | None, publish) -> int:
    balances, inputs = _inputs(source, check=publish is None)
    print(f"{len(balances)} holders, total supply {allocation_total(balances)}")
    require_supply(balances)
    bundle = read_unique_json(BUNDLE_PATH)
    expected = expected_bundle_payload(bundle, balances, inputs.get(REGISTRY_PATH.stem))

    if publish is None:
        if not same_json(expected, bundle):
            raise SystemExit("contracts_mainnet.json is stale; run sync-mainnet-allocations.py")
        print("contracts_mainnet.json matches mainnet_allocations.json")
        return 0

    publish({BUNDLE_PATH.stem: expected, **inputs})
    print(f"updated {BUNDLE_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
