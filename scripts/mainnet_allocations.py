"""Parse ``contracts/mainnet_allocations.json``: the migrated genesis balances.

Each entry must reach genesis exactly as written. Anything that could change
on the way (a JSON number rounded through a float, a holder listed twice, more
fractional digits than the VM keeps, a key spelling no signer spends from) is
refused here, before it becomes chain state.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

SCHEMA = "xian.mainnet_allocations.v1"
CHAIN_ID = "xian-mainnet-1"
# A plain non-negative decimal with at most the VM's 30 fractional digits.
AMOUNT_TEXT = re.compile(r"[0-9]+(\.[0-9]{1,30})?")
# Exclusive upper bound of a V2 decimal, including currency's summed supply.
DECIMAL_SUPPLY_LIMIT = Decimal("1e61")
SUPPLY = 111_111_111
# An account key as signers spend from it: lowercase 64-hex.
ACCOUNT_KEY = re.compile(r"[0-9a-f]{64}")
# A named holder (a contract), as the submission contract allows names.
ACCOUNT_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
# A name made only of hex digits this long is a mangled key, not a contract.
MANGLED_KEY_LENGTH = 32
# Anyone may deploy a con_ name after genesis and so spend its balance, unless
# the genesis bundle deploys it.
USER_CONTRACT_PREFIX = "con_"
FOUNDATION = "con_foundation"
FOUNDATION_BALANCE = 1_000_000
# The stake that each of the first validators gets from the treasury.
BONUS = 500_000
MAX_BONUSES = 5
# Keep the marker stable so both launch scripts recognize earlier cutovers.
CUTOVER_NOTE = "built by scripts/cutover_allocations.py. They come out of the share of the DAO."


def require_before_cutover(document: dict[str, Any], path: Path) -> None:
    # A registered holder may have a separate founding share. The address
    # alone cannot tell us whether this document has paid the holder too.
    notes = document.get("notes")
    if isinstance(notes, list) and any(
        isinstance(note, str) and note.endswith(CUTOVER_NOTE) for note in notes
    ):
        raise ValueError(f"{path} already contains the result of a cutover")


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError(f"duplicate key {key!r} in genesis input")
        payload[key] = value
    return payload


def read_unique_json(path: Path) -> dict[str, Any]:
    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_object,
    )


def same_json(left: Any, right: Any) -> bool:
    """Python equality alone treats true, 1 and 1.0 as interchangeable."""
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def require_public_records(records: Any) -> None:
    """Only copy public records that the node can install at genesis."""
    from xian_accounts.hybrid import AccountRecord

    if not isinstance(records, dict):
        raise ValueError("the records must be an object keyed by account")
    for index, (account, value) in enumerate(records.items(), 1):
        if not isinstance(account, str) or not ACCOUNT_KEY.fullmatch(account):
            raise ValueError(f"public record {index} needs a lowercase 64-hex account")
        try:
            AccountRecord.from_dict(value)
        except ValueError as error:
            raise ValueError(f"invalid public record {index}: {error}") from error


def launch_contract(bundle: dict[str, Any], name: str) -> dict[str, Any]:
    contracts = bundle.get("contracts") if isinstance(bundle, dict) else None
    if not isinstance(contracts, list):
        raise ValueError("contract bundle must contain a contracts list")
    matches = [
        row for row in contracts if isinstance(row, dict) and row.get("name") == name
    ]
    if len(matches) != 1:
        raise ValueError(f"launch bundle needs exactly one {name} contract")
    return matches[0]


def require_account(account: Any) -> str:
    if not isinstance(account, str) or not (
        ACCOUNT_KEY.fullmatch(account) or ACCOUNT_NAME.fullmatch(account)
    ):
        raise ValueError(
            f"allocation account is not a canonical key or contract name: {account!r}"
        )
    if (
        len(account) >= MANGLED_KEY_LENGTH
        and len(account) != 64
        and all(character in "0123456789abcdef" for character in account)
    ):
        raise ValueError(f"allocation account looks like a truncated key: {account!r}")
    if account.startswith(USER_CONTRACT_PREFIX) and account != FOUNDATION:
        raise ValueError(
            f"allocation account {account!r} is a user contract name the first "
            "deployer of that name would control"
        )
    return account


def require_amount(account: str, amount: Any) -> str:
    if not isinstance(amount, str) or not AMOUNT_TEXT.fullmatch(amount):
        raise ValueError(
            f"allocation for {account} must be a plain decimal string with at most "
            f"30 fractional digits: {amount!r}"
        )
    return amount


def _require_header(payload: dict[str, Any], path: Path) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"allocation must be an object in {path}")
    expected = {
        "schema": SCHEMA,
        "schema_version": 1,
        "network": "mainnet",
        "chain_id": CHAIN_ID,
    }
    for field, value in expected.items():
        if type(payload.get(field)) is not type(value) or payload[field] != value:
            raise ValueError(f"allocation {field} must be {value!r} in {path}")
    unknown = payload.keys() - expected.keys() - {"currency", "notes"}
    if unknown:
        raise ValueError(f"unsupported allocation fields {sorted(unknown)} in {path}")


def _require_balances(payload: dict[str, Any], path: Path) -> dict[str, Any]:
    currency = payload.get("currency")
    balances = currency.get("balances") if isinstance(currency, dict) else None
    if not isinstance(balances, dict) or not balances:
        raise ValueError(
            f"allocation currency.balances must be a non-empty object in {path}"
        )
    unknown = currency.keys() - {"balances"}
    if unknown:
        raise ValueError(f"unsupported currency fields {sorted(unknown)} in {path}")
    return balances


def load_allocation_balances(path: Path) -> dict[str, str]:
    """The allocation balances by account, as the exact decimal text written."""
    return allocation_balances(read_unique_json(path), path)


def allocation_balances(payload: dict[str, Any], path: Path) -> dict[str, str]:
    """Validate the same document whose allocation notes the caller inspected."""
    _require_header(payload, path)
    balances = _require_balances(payload, path)
    normalized = {
        require_account(account): require_amount(account, amount)
        for account, amount in balances.items()
    }
    total = allocation_total(normalized)
    if total <= 0:
        raise ValueError(f"allocation total supply must be positive in {path}")
    if total >= DECIMAL_SUPPLY_LIMIT:
        raise ValueError(f"allocation total supply exceeds the VM decimal range in {path}")
    return normalized


def require_supply(balances: dict[str, str]) -> None:
    total = allocation_total(balances)
    if total != SUPPLY:
        raise ValueError(f"the allocation adds up to {total}, not {SUPPLY}")


def allocation_total(balances: dict[str, str]) -> Decimal:
    parts = [amount.partition(".") for amount in balances.values()]
    places = max((len(fraction) for _, _, fraction in parts), default=0)
    scale = 10**places
    units = sum(
        int(whole) * scale + int(fraction.ljust(places, "0") or "0")
        for whole, _, fraction in parts
    )
    return Decimal(f"{units // scale}.{units % scale:0{places}d}")
