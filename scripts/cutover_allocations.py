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
import sys
from pathlib import Path
from typing import Any

from nacl.bindings import crypto_core_ed25519_is_valid_point

sys.path.insert(0, str(Path(__file__).absolute().parent))
from mainnet_allocations import (  # noqa: E402
    ACCOUNT_KEY,
    ACCOUNT_NAME,
    AMOUNT_TEXT,
    MANGLED_KEY_LENGTH,
    load_allocation_balances,
    read_unique_json,
)

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
SCHEMA = "xian.balance_snapshot.v1"
ASSETS = ("XIAN", "USDC")
UNIT = 10**30  # the VM keeps 30 fractional digits
SUPPLY = 111_111_111 * UNIT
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


def load_snapshot(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
    """The source and the balances by address, reconciled with the stated totals."""
    snapshot = _exact(
        read_unique_json(path), {"schema", "source", "totals", "balances"}, "snapshot fields:"
    )
    if snapshot["schema"] != SCHEMA:
        raise ValueError(f"snapshot schema must be {SCHEMA}")
    source = _exact(snapshot["source"], {"chain_id", "height", "block_hash"}, "snapshot source")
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


def load_shares(path: Path, holders: dict, records: dict, foundation: str) -> dict[str, int]:
    shares = {name: units(amount, name) for name, amount in load_allocation_balances(path).items()}
    if sum(shares.values()) != SUPPLY:
        raise ValueError(f"the shares in {path} do not add up to {text(SUPPLY)}")
    for address in sorted(filter(ACCOUNT_KEY.fullmatch, shares.keys() - records.keys())):
        # The output of a run has the holders in it. A second run would pay them twice.
        if address != foundation:
            raise ValueError(f"{path} already contains a holder: {address}")
        if address in holders:
            raise ValueError(f"{address} has a share and no key record, so it can't be listed")
    return shares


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
    if sum(balances.values()) != SUPPLY:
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


def convert(source: dict, holders: dict, shares: dict, records: dict, options: dict) -> dict:
    """The four output documents by file name."""
    minimum, transition_chi = options["minimum"], options["transition_chi"]
    minimum_usdc = options["minimum_usdc"]
    cost = _upgrade_cost(transition_chi, options["chi_per_xian"], minimum)
    funded = {address: held for address, held in holders.items() if any(held.values())}
    left = {a: kind for a in funded if (kind := reason_to_leave(a))}
    usable = {address: funded[address] for address in sorted(funded.keys() - left.keys())}
    ignored = {
        address: held
        for address, held in usable.items()
        if held["XIAN"] < minimum and held["USDC"] < minimum_usdc
    }
    carried = {address: held for address, held in usable.items() if address not in ignored}
    bridge = _check_bridge(options["bridge"], holders, carried)
    registered = {address: carried[address] for address in carried if address in records}
    listed = {address: carried[address] for address in carried if address not in records}
    missing = {a: minimum - held["XIAN"] for a, held in listed.items() if held["XIAN"] < minimum}
    paid = {a: held["XIAN"] + missing.get(a, 0) for a, held in carried.items()}
    balances = _pay(shares, {address: amount for address, amount in paid.items() if amount})
    top_up = {"addresses": len(missing), "xian": text(sum(missing.values()))}
    small = {"addresses": len(ignored)} | {a.lower(): text(_total(ignored, a)) for a in ASSETS}
    rule = {"minimum_xian": text(minimum), "minimum_usdc": text(minimum_usdc)}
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
                f"Balances of {source['chain_id']} at height {source['height']}, "
                "built by scripts/cutover_allocations.py. They come out of the share of the DAO.",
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
            "snapshot": {
                "sha256": options["sha256"],
                "addresses": len(holders),
                **{asset.lower(): text(_total(holders, asset)) for asset in ASSETS},
            },
            "rule": rule,
            "listed": {
                "addresses": len(listed),
                **{asset.lower(): text(_total(listed, asset)) for asset in ASSETS},
                "usdc_only": sum(not held["XIAN"] for held in listed.values()),
            },
            "top_up": top_up,
            "ignored": small,
            "with_record": {
                "addresses": len(registered),
                **{asset.lower(): text(_total(registered, asset)) for asset in ASSETS},
            },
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
            "shares_without_record": sorted(
                name for name in shares if ACCOUNT_KEY.fullmatch(name) and name not in records
            ),
        },
    }


def _bridge(address: str | None, wrapped: str | None) -> dict | None:
    if (address is None) != (wrapped is None):
        raise ValueError("give the bridge address and the wrapped supply together")
    return address and {"address": address, "wrapped": units(wrapped, "the wrapped supply")}


def _run(args: argparse.Namespace) -> dict:
    source, holders = load_snapshot(args.snapshot)
    records = read_unique_json(args.records) if args.records else {}
    contracts = {
        contract["name"]: contract.get("constructor_args")
        for contract in read_unique_json(args.bundle)["contracts"]
    }
    options = {
        "minimum": units(args.minimum_xian, "the XIAN minimum"),
        "minimum_usdc": units(args.minimum_usdc, "the USDC minimum"),
        "bridge": _bridge(args.bridge_address, args.wrapped_supply),
        "transition_chi": args.transition_chi,
        "chi_per_xian": contracts["chi_cost"]["initial_rate"],
        "sha256": hashlib.sha256(args.snapshot.read_bytes()).hexdigest(),
    }
    shares = load_shares(args.base, holders, records, contracts["foundation"]["vk"])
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
        documents = _run(args)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, document in documents.items():
        path = args.output_dir / f"{name}.json"
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    report = documents["report"]
    print(json.dumps({k: report[k] for k in ("rule", "ignored", "top_up", "supply")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
