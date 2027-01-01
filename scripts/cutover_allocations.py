#!/usr/bin/env python3
"""Turn a balance snapshot of the old network into inputs of the mainnet genesis.

Each old Ed25519 address keeps its balance and may register its first keys once.
An address below both minimums, for XIAN and for USDC, stays out. One that stays in
for its USDC is topped up to the XIAN minimum, so it can pay its upgrade. All of it
comes out of the DAO's share, so the supply stays the same. The output depends only
on the inputs.

What the tool can't decide is only listed in the report: balances of contracts and
of addresses nobody can sign for, and the USDC balances.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from nacl.bindings import crypto_core_ed25519_is_valid_point
from xian_accounts.hybrid import uint64

sys.path.insert(0, str(Path(__file__).absolute().parent))
from launch_checksums import CUTOVER, SNAPSHOT, regular_file  # noqa: E402
from launch_files import publish_documents, read_launch_files  # noqa: E402
from mainnet_allocations import (  # noqa: E402
    ACCOUNT_KEY,
    ACCOUNT_NAME,
    AMOUNT_TEXT,
    CUTOVER_NOTE,
    DECIMAL_SUPPLY_LIMIT,
    MANGLED_KEY_LENGTH,
    allocation_balances,
    launch_contract,
    read_unique_json,
    require_before_cutover,
    require_public_records,
    require_supply,
    unique_object,
)

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
SCHEMA = "xian.balance_snapshot.v1"
ASSETS = ("XIAN", "USDC")
UNIT = 10**30  # the VM keeps 30 fractional digits
DAO = "dao"
# Entries whose balance is not carried over, by the reason.
LEFT = ("uppercase", "invalid_key", "contract_name")


def units(value: Any, what: str) -> int:
    if not isinstance(value, str) or not AMOUNT_TEXT.fullmatch(value):
        raise ValueError(f"{what} must be a plain decimal string with at most 30 places: {value!r}")
    whole, _, fraction = value.partition(".")
    return int(whole) * UNIT + int(fraction.ljust(30, "0"))


def text(amount: int) -> str:
    whole, fraction = divmod(amount, UNIT)
    return f"{whole}.{fraction:030d}".rstrip("0").rstrip(".")


def _exact(value: Any, fields: set[str], what: str) -> dict[str, Any]:
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError(f"{what} must have exactly the fields {sorted(fields)}")
    return value


def snapshot_source(value: Any) -> dict[str, Any]:
    source = _exact(value, {"chain_id", "height", "block_hash"}, "snapshot source")
    chain, height, block_hash = source["chain_id"], source["height"], source["block_hash"]
    if not isinstance(chain, str) or not chain.strip():
        raise ValueError("snapshot source requires a nonempty chain_id")
    if type(height) is not int or height < 1:
        raise ValueError("snapshot source requires a positive integer height")
    if not isinstance(block_hash, str) or not re.fullmatch("[0-9a-fA-F]{64}", block_hash):
        raise ValueError("snapshot source requires a 64-digit hexadecimal block_hash")
    return source


def load_snapshot(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
    """The source and the balances by address, reconciled with the stated totals."""
    with read_launch_files(path.parent):
        source, holders, _ = _snapshot_with_digest(path)
    return source, holders


def _snapshot_with_digest(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, int]], str]:
    # Another operator may replace the snapshot while we read the remaining inputs.
    raw = regular_file(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if path.name == "snapshot.json":
        SNAPSHOT.verify(path.parent, known={path.name: digest})
    source, holders = _parse_snapshot(raw)
    return source, holders, digest


def _parse_snapshot(raw: bytes) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
    snapshot = _exact(
        json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object),
        {"schema", "source", "totals", "balances"},
        "snapshot fields:",
    )
    if snapshot["schema"] != SCHEMA:
        raise ValueError(f"snapshot schema must be {SCHEMA}")
    source = snapshot_source(snapshot["source"])
    if not isinstance(snapshot["balances"], list) or not snapshot["balances"]:
        raise ValueError("snapshot balances must be a non-empty list")
    holders: dict[str, dict[str, int]] = {}
    for row in snapshot["balances"]:
        address = _exact(row, {"address", *ASSETS}, "snapshot entry")["address"]
        if not isinstance(address, str):
            raise ValueError(f"snapshot entry has no address: {row!r}")
        if address in holders:
            raise ValueError(f"address is twice in the snapshot: {address}")
        holders[address] = {asset: units(row[asset], f"{asset} of {address}") for asset in ASSETS}
    totals = _exact(snapshot["totals"], set(ASSETS), "snapshot totals")
    for asset in ASSETS:
        total, stated = _total(holders, asset), units(totals[asset], f"total of {asset}")
        if total != stated:
            raise ValueError(f"{asset} balances add up to {text(total)}, not {text(stated)}")
    return source, holders


def _total(holders: dict[str, dict[str, int]], asset: str) -> int:
    return sum(balance[asset] for balance in holders.values())


def _usable_key(address: str) -> bool:
    return bool(ACCOUNT_KEY.fullmatch(address)) and crypto_core_ed25519_is_valid_point(
        bytes.fromhex(address)
    )


def reason_to_leave(address: str) -> str | None:
    """Why nobody could sign for this address on the new network, or None."""
    if _usable_key(address):
        return None
    if _usable_key(address.lower()):
        return "uppercase"
    is_hex = all(character in "0123456789abcdef" for character in address)
    if ACCOUNT_NAME.fullmatch(address) and not (is_hex and len(address) >= MANGLED_KEY_LENGTH):
        return "contract_name"
    return "invalid_key"


def _upgrade_cost(transition_chi: int, chi_per_xian: int, minimum: int) -> int:
    cost = -(-transition_chi * UNIT // chi_per_xian)
    if transition_chi <= 0 or minimum < cost:
        raise ValueError(
            f"a minimum of {text(minimum)} XIAN does not cover one upgrade: "
            f"{transition_chi} chi are {text(cost)} XIAN"
        )
    return cost


def load_shares(path: Path, records: dict) -> dict[str, int]:
    document = read_unique_json(path)
    shares = allocation_balances(document, path)
    require_supply(shares)
    require_before_cutover(document, path)
    if holders := sorted(filter(ACCOUNT_KEY.fullmatch, shares.keys() - records.keys())):
        raise ValueError(f"{path} already contains a holder: {holders[0]}")
    return {name: units(amount, name) for name, amount in shares.items()}


def _pay(shares: dict[str, int], paid: dict[str, int]) -> dict[str, int]:
    """Every payment comes out of the share of the DAO."""
    rest = shares.get(DAO, 0) - sum(paid.values())
    if rest < 0:
        raise ValueError(f"the holders need {text(-rest)} XIAN more than the share of the DAO")
    balances = {name: amount for name, amount in shares.items() if name != DAO}
    if rest:
        balances[DAO] = rest
    for address, amount in sorted(paid.items()):
        balances[address] = balances.get(address, 0) + amount
    if sum(balances.values()) != sum(shares.values()):
        raise AssertionError("the allocation does not add up to the supply")
    return balances


def _check_bridge(bridge: dict | None, holders: dict, carried: dict) -> dict | None:
    """The wrapped XIAN on the other chain must be covered by the bridge's balance."""
    if bridge is None:
        return None
    address, wrapped = bridge["address"], bridge["wrapped"]
    if address not in holders:
        raise ValueError(f"the bridge {address} is not in the snapshot")
    if address not in carried:
        raise ValueError(f"the bridge {address} gets no balance on the new network")
    held = holders[address]["XIAN"]
    if held < wrapped:
        raise ValueError(
            f"the bridge {address} holds {text(held)} XIAN, less than the {text(wrapped)} wrapped"
        )
    return {"address": address, "xian": text(held), "wrapped": text(wrapped)}


def _left_report(holders: dict, left: dict[str, str], empty: int) -> dict[str, Any]:
    entries: dict[str, list] = {kind: [] for kind in LEFT}
    for address, kind in sorted(left.items()):
        entry = {"address": address} | {a.lower(): text(holders[address][a]) for a in ASSETS}
        if kind == "uppercase":
            entry["lowercase_also_present"] = address.lower() in holders
        entries[kind].append(entry)
    totals = {a.lower(): text(_total({k: holders[k] for k in left}, a)) for a in ASSETS}
    return totals | {"empty": empty} | entries


def _group(funded: dict, records: dict, options: dict) -> tuple[dict, ...]:
    """The holders by what they get, each sorted: a reason to leave them out, too little
    to carry over, a record already, or a listing."""
    left, ignored, registered, listed = {}, {}, {}, {}
    for address, held in sorted(funded.items()):
        if kind := reason_to_leave(address):
            left[address] = kind
        elif held["XIAN"] < options["minimum"] and held["USDC"] < options["minimum_usdc"]:
            ignored[address] = held
        else:
            (registered if address in records else listed)[address] = held
    return left, ignored, registered, listed


def _sums(holders: dict) -> dict[str, Any]:
    totals = {asset.lower(): text(_total(holders, asset)) for asset in ASSETS}
    return {"addresses": len(holders)} | totals


def convert(source: dict, holders: dict, shares: dict, records: dict, options: dict) -> dict:
    """The four output documents by file name."""
    minimum, transition_chi = options["minimum"], options["transition_chi"]
    cost = _upgrade_cost(transition_chi, options["chi_per_xian"], minimum)
    funded = {address: held for address, held in holders.items() if any(held.values())}
    left, ignored, registered, listed = _group(funded, records, options)
    carried = dict(sorted((registered | listed).items()))
    bridge = _check_bridge(options["bridge"], holders, carried)
    missing = {a: minimum - held["XIAN"] for a, held in listed.items() if held["XIAN"] < minimum}
    paid = {a: held["XIAN"] + missing.get(a, 0) for a, held in carried.items()}
    balances = _pay(shares, {address: amount for address, amount in paid.items() if amount})
    top_up = {"addresses": len(missing), "xian": text(sum(missing.values()))}
    small = _sums(ignored)
    rule = {"minimum_xian": text(minimum), "minimum_usdc": text(options["minimum_usdc"])}
    policy = {"version": 2, "transition_chi": transition_chi}
    if listed:
        policy["enrollment_open"] = True
    usdc = {address: held["USDC"] for address, held in carried.items() if held["USDC"]}
    return {
        "mainnet_allocations": {
            "schema": "xian.mainnet_allocations.v1",
            "schema_version": 1,
            "network": "mainnet",
            "chain_id": "xian-mainnet-1",
            "currency": {"balances": {name: text(amount) for name, amount in balances.items()}},
            "notes": [
                f"Balances of {source['chain_id']} at height {source['height']}, {CUTOVER_NOTE}",
                f"Addresses with less than {rule['minimum_xian']} XIAN and less than "
                f"{rule['minimum_usdc']} USDC are not included: {small['addresses']} addresses "
                f"with {small['xian']} XIAN, which stay with the DAO, and {small['usdc']} USDC.",
                f"Listed addresses with less than {rule['minimum_xian']} XIAN and at least "
                f"{rule['minimum_usdc']} USDC start with {rule['minimum_xian']} XIAN so they can "
                f"pay the upgrade: {top_up['addresses']} addresses, {top_up['xian']} XIAN added.",
            ],
        },
        "mainnet_account_registry": {
            "policy": policy,
            "records": dict(sorted(records.items())),
            "legacy": sorted(listed),
        },
        "usdc_balances": {
            "source": source,
            "balances": {address: text(amount) for address, amount in usdc.items()},
            "total": text(sum(usdc.values())),
        },
        "report": {
            "source": source,
            "snapshot": {"sha256": options["sha256"]} | _sums(holders),
            "rule": rule,
            "listed": _sums(listed)
            | {"usdc_only": sum(not held["XIAN"] for held in listed.values())},
            "top_up": top_up,
            "ignored": small,
            "with_record": _sums(registered),
            "not_carried": _left_report(holders, left, len(holders) - len(funded)),
            "bridge": bridge,
            "upgrade": {
                "transition_chi": transition_chi,
                "chi_per_xian": options["chi_per_xian"],
                "xian": text(cost),
            },
            "supply": {
                "holders": text(sum(paid.values())),
                "dao_before": text(shares.get(DAO, 0)),
                "dao_after": text(balances.get(DAO, 0)),
                "other_shares": {n: text(a) for n, a in sorted(shares.items()) if n != DAO},
                "total": text(sum(balances.values())),
            },
        },
    }


def _bridge(address: str | None, wrapped: str | None) -> dict | None:
    if (address is None) != (wrapped is None):
        raise ValueError("give the bridge address and the wrapped supply together")
    if address is None:
        return None
    return {"address": address, "wrapped": units(wrapped, "the wrapped supply")}


def _initial_rate(bundle: dict) -> int:
    args = launch_contract(bundle, "chi_cost").get("constructor_args")
    rate = args.get("initial_rate") if isinstance(args, dict) else None
    if type(rate) is not int or not 0 < rate < DECIMAL_SUPPLY_LIMIT:
        raise ValueError("chi_cost requires an integer initial_rate between 1 and 10^61 - 1")
    return rate


def _run(args: argparse.Namespace) -> dict:
    source, holders, digest = _snapshot_with_digest(args.snapshot)
    records = read_unique_json(args.records) if args.records else {}
    require_public_records(records)
    options = {
        "minimum": units(args.minimum_xian, "the XIAN minimum"),
        "minimum_usdc": units(args.minimum_usdc, "the USDC minimum"),
        "bridge": _bridge(args.bridge_address, args.wrapped_supply),
        "transition_chi": uint64(args.transition_chi),
        "chi_per_xian": _initial_rate(read_unique_json(args.bundle)),
        "sha256": digest,
    }
    shares = load_shares(args.base, records)
    return convert(source, holders, shares, records, options)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--snapshot", type=Path, required=True, help="balances of the old network")
    parser.add_argument("--records", type=Path, help="public key records by address")
    parser.add_argument(
        "--base",
        type=Path,
        default=CONTRACTS / "mainnet_allocations.json",
        help="the shares before the holders are paid",
    )
    parser.add_argument("--bundle", type=Path, default=CONTRACTS / "contracts_mainnet.json")
    parser.add_argument("--minimum-xian", default="10", help="lowest balance of a listed address")
    parser.add_argument(
        "--minimum-usdc", default="1", help="USDC that keeps an address with less XIAN"
    )
    parser.add_argument("--bridge-address", help="address of the old bridge, to check its balance")
    parser.add_argument("--wrapped-supply", help="wrapped XIAN on the other chain")
    parser.add_argument("--transition-chi", type=int, default=4096, help="price of one upgrade")
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        inputs = (args.snapshot, args.base, args.bundle, args.records)
        with read_launch_files(*(p.parent for p in inputs if p)):
            documents = _run(args)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    publish_documents(args.output_dir, documents, review=CUTOVER)
    report = documents["report"]
    print(json.dumps({k: report[k] for k in ("rule", "ignored", "top_up", "supply")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
