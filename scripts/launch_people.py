#!/usr/bin/env python3
"""Put the operators, the foundation members and their public records into the mainnet draft.

Each operator gets the bonus stake out of the share of the DAO. The input holds
only public data. Fill it on the day of the launch, or with throwaway accounts for
a rehearsal in a copy of this repository. The old holders come afterwards, with
cutover_allocations.py.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).absolute().parent))
from launch_checksums import CUTOVER, GENESIS_INPUTS  # noqa: E402
from launch_files import read_launch_files, update_launch_files  # noqa: E402
from mainnet_allocations import (  # noqa: E402
    BONUS,
    FOUNDATION,
    FOUNDATION_BALANCE,
    MAX_BONUSES,
    SUPPLY,
    launch_contract,
    read_unique_json,
    require_before_cutover,
    require_public_records,
)

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
FIELDS = {"operators", "foundation_members", "nameservice_manager", "dex_owner"}
POWER = 10
POLICY = {"version": 2, "transition_chi": 4096}
CONSENSUS_KEY = re.compile(r"[0-9a-f]{3904}")


def _exact(value: Any, fields: set[str], what: str) -> None:
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError(f"{what} must have exactly the fields {sorted(fields)}")


def _check_operator(operator: Any, what: str) -> None:
    fields = {"account", "consensus_key"}
    if isinstance(operator, dict) and "reward_account" in operator:
        fields.add("reward_account")
    _exact(operator, fields, what)
    if not isinstance(operator["account"], str):
        raise ValueError(f"{what} needs an account")
    key = operator["consensus_key"]
    if not isinstance(key, str) or not CONSENSUS_KEY.fullmatch(key):
        raise ValueError(f"{what} needs an ML-DSA-65 public consensus key in lowercase hex")


def _operator_accounts(entries: Any) -> list[str]:
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_BONUSES:
        raise ValueError(f"the draft needs 1 to {MAX_BONUSES} operators")
    for number, operator in enumerate(entries, 1):
        _check_operator(operator, f"operator {number}")
    operators = [operator["account"] for operator in entries]
    if len(set(operators)) != len(operators):
        raise ValueError("an operator is named twice")
    if len({operator["consensus_key"] for operator in entries}) != len(operators):
        raise ValueError("a consensus key is listed twice")
    return operators


def _check_members(members: Any) -> None:
    if (
        not isinstance(members, list)
        or len(members) != 3
        or not all(isinstance(member, str) for member in members)
        or len(set(members)) != 3
    ):
        raise ValueError("the draft needs three foundation members")


def _check(people: dict[str, Any], records: dict[str, Any]) -> None:
    _exact(people, FIELDS, "the people")
    require_public_records(records)
    operators = _operator_accounts(people["operators"])
    members = people["foundation_members"]
    _check_members(members)
    rewarded = [_reward_account(operator) for operator in people["operators"]]
    roles = [people["nameservice_manager"], people["dex_owner"]]
    # The foundation may manage a product or receive rewards. It cannot
    # sign for a validator or vote in place of one of its own members.
    other_accounts = [account for account in rewarded + roles if account != FOUNDATION]
    for account in [*operators, *members, *other_accounts]:
        if not isinstance(account, str) or account not in records:
            raise ValueError(f"there is no key record of {account}")


def _reward_account(operator: dict[str, str]) -> str:
    return operator.get("reward_account", operator["account"])


def _constructor_changes(people: dict[str, Any], balances: dict[str, str]) -> dict[str, dict]:
    operators = people["operators"]
    names = [operator["account"] for operator in operators]
    return {
        "currency": {"initial_balances": balances},
        "validators": {
            "genesis_nodes": names,
            "genesis_self_bonds": dict.fromkeys(names, BONUS),
            "genesis_bonuses": dict.fromkeys(names, BONUS),
            "genesis_powers": dict.fromkeys(names, POWER),
            "genesis_reward_keys": {each["account"]: _reward_account(each) for each in operators},
            "genesis_consensus_keys": {
                each["account"]: each["consensus_key"] for each in operators
            },
        },
        "governance": {
            f"{level}_threshold_{part}": value
            for level in ("approval", "emergency")
            for part, value in (("numerator", 4), ("denominator", 5))
        },
        "con_nameservice": {"manager_account": people["nameservice_manager"]},
        "con_pairs": {"owner_account": people["dex_owner"]},
        FOUNDATION: {"seats": dict.fromkeys(people["foundation_members"], 1)},
    }


def fill(contracts_dir: Path, people: dict[str, Any], records: dict[str, Any]) -> dict[str, str]:
    """Change the bundle and the allocation. Returns the shares before the holders are paid."""
    _check(people, records)
    with update_launch_files(contracts_dir) as publish:
        CUTOVER.verify(contracts_dir, files=GENESIS_INPUTS)
        return _fill(contracts_dir, people, records, publish)


def _fill(contracts_dir, people, records, publish):
    bonuses = BONUS * len(people["operators"])
    balances = {
        FOUNDATION: str(FOUNDATION_BALANCE),
        "validators": str(bonuses),
        "dao": str(SUPPLY - FOUNDATION_BALANCE - bonuses),
    }
    allocation_path = contracts_dir / "mainnet_allocations.json"
    allocation = read_unique_json(allocation_path)
    require_before_cutover(allocation, allocation_path)
    allocation["currency"]["balances"] = balances
    bundle_path = contracts_dir / "contracts_mainnet.json"
    bundle = read_unique_json(bundle_path)
    for name, changes in _constructor_changes(people, balances).items():
        launch_contract(bundle, name)["constructor_args"] |= changes
    bundle["account_registry"] = {
        "policy": POLICY,
        "records": dict(sorted(records.items())),
    }
    publish({allocation_path.stem: allocation, bundle_path.stem: bundle})
    return balances


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--people", type=Path, required=True, help="who runs what, by account")
    parser.add_argument("--records", type=Path, required=True, help="public key records by account")
    parser.add_argument("--contracts-dir", type=Path, default=CONTRACTS)
    args = parser.parse_args(argv)
    try:
        with read_launch_files(args.people.parent, args.records.parent):
            people = read_unique_json(args.people)
            records = read_unique_json(args.records)
        balances = fill(args.contracts_dir, people, records)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(f"{len(people['operators'])} operators and three foundation members: {balances}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
