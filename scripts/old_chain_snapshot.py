#!/usr/bin/env python3
"""Turn the exported state of an old node into the snapshot for cutover_allocations.py.

The export is `exported_state.json`, written by `xian/tools/export_state.py` of the old
node. It names its height and the application hash after that block. The header of the
next block has the same hash, so the saved reply to `/block?height=<height + 1>` proves
both and gives the hash of the block.

Deposits of the old validators go back to their owners. Everything else that somebody
has to decide is only listed in the report: balances of contracts, streams, negative
balances and the difference to the supply of the new network.
"""

from __future__ import annotations

import argparse
import codecs
import hashlib
import json
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).absolute().parent))
from cutover_allocations import SCHEMA, UNIT, snapshot_source, text  # noqa: E402
from launch_checksums import SNAPSHOT  # noqa: E402
from launch_files import publish_documents, read_launch_files  # noqa: E402
from mainnet_allocations import SUPPLY, read_unique_json, unique_object  # noqa: E402

PIECE = 1 << 20
KEY_LENGTH = 64
SPACE = " \t\r\n"
LEDGER = "currency"
ESCROW = "masternodes"
DEPOSITS = f"{ESCROW}.holdings:"
STREAMS = f"{LEDGER}.streams:"
STREAM_FIELDS = ("sender", "receiver", "rate", "begins", "closes", "claimed")


class ExportReader:
    """Reads the export piece by piece, because the state may not fit into memory."""

    def __init__(self, path: Path):
        self.path = path
        self.file = path.open("rb")
        self.sha256 = hashlib.sha256()
        self.characters = codecs.getincrementaldecoder("utf-8")()
        self.decoder = json.JSONDecoder(parse_float=Decimal, object_pairs_hook=unique_object)
        self.buffer, self.at, self.ended = "", 0, False

    def more(self) -> bool:
        piece = self.file.read(max(PIECE, len(self.buffer) - self.at))
        self.sha256.update(piece)
        self.ended = not piece
        self.buffer = self.buffer[self.at :] + self.characters.decode(piece, self.ended)
        self.at = 0
        return not self.ended

    def next(self) -> str:
        """The next character that is not a space, or nothing at the end."""
        while True:
            while self.at < len(self.buffer) and self.buffer[self.at] in SPACE:
                self.at += 1
            if self.at < len(self.buffer):
                return self.buffer[self.at]
            if not self.more():
                return ""

    def take(self, *expected: str) -> str:
        found = self.next()
        if found not in expected:
            reason = "is no export" if found else "ends too early"
            raise ValueError(f"{self.path} {reason}: expected {' or '.join(expected)}")
        self.at += 1
        return found

    def value(self) -> Any:
        self.next()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.at)
            except json.JSONDecodeError as error:
                if not self.more():
                    raise ValueError(f"{self.path} ends too early or is damaged") from error
                continue
            # A number at the end of the piece may go on in the next one.
            if end < len(self.buffer) or not self.more():
                self.at = end
                return value

    def items(self, closing: str) -> Iterator[None]:
        """Stops before each item of a list or an object, and after its end."""
        if self.next() == closing:
            self.at += 1
            return
        while True:
            yield
            if self.take(",", closing) == closing:
                return

    def fields(self) -> Iterator[tuple[str, Any]]:
        """Each field with its value. The items of a list come one by one, with its name."""
        self.take("{")
        seen = set()
        for _ in self.items("}"):
            name = self.value()
            if name in seen:
                raise ValueError(f"{self.path} has {name!r} twice")
            seen.add(name)
            self.take(":")
            if self.next() != "[":
                if name == "genesis":
                    raise ValueError(f"{self.path} has no list named genesis")
                yield name, self.value()
                continue
            if name in {"number", "hash"}:
                raise ValueError("the export height and hash cannot be lists")
            self.take("[")
            for _ in self.items("]"):
                yield name, self.value()
        if self.next():
            raise ValueError(f"{self.path} goes on after the end")
        if "genesis" not in seen:
            raise ValueError(f"{self.path} has no list named genesis")


@dataclass
class OldState:
    """What the snapshot and its report need from the export."""

    usdc: str
    head: dict[str, Any] = field(default_factory=dict)
    balances: dict[str, dict[str, int]] = field(default_factory=lambda: {"XIAN": {}, "USDC": {}})
    approvals: dict[str, int] = field(default_factory=lambda: {"XIAN": 0, "USDC": 0})
    deposits: dict[str, int] = field(default_factory=dict)
    streams: dict[str, dict] = field(default_factory=lambda: defaultdict(dict))
    contracts: dict[str, dict] = field(default_factory=lambda: defaultdict(dict))
    total_supply: int | None = None
    sha256: str = ""
    state_sha256: str = ""

    def add(self, key: str, value: Any) -> None:
        contract, _, variable = key.partition(".")
        if variable in ("__code__", "__owner__", "__developer__"):
            self.contracts[contract][variable] = value
        elif key == f"{LEDGER}.metadata:total_supply":
            self.total_supply = amount(key, value)
        elif key.startswith(DEPOSITS):
            self.deposits[key.removeprefix(DEPOSITS)] = amount(key, value)
        elif key.startswith(STREAMS):
            stream, _, name = key.removeprefix(STREAMS).rpartition(":")
            self.streams[stream][name] = value
        elif contract in (LEDGER, self.usdc) and variable.startswith("balances:"):
            self.add_balance("XIAN" if contract == LEDGER else "USDC", key, value)

    def add_balance(self, asset: str, key: str, value: Any) -> None:
        holder, *spender = key.partition(":")[2].split(":")
        if len(spender) > 1:
            raise ValueError(f"{key} is neither a balance nor an approval")
        if spender:
            self.approvals[asset] += 1
        else:
            self.balances[asset][holder] = amount(key, value)


def amount(key: str, value: Any) -> int:
    """The exact number of units behind any spelling of the old encoder."""
    if isinstance(value, dict) and len(value) == 1:
        value = value.get("__fixed__", value.get("__big_int__"))
        # Decimal also accepts booleans and lists of digits. Only convert
        # text and give all other wrapped values the same checks as raw ones.
        if isinstance(value, str):
            try:
                value = Decimal(value)
            except InvalidOperation as error:
                raise ValueError(f"{key} is no amount: {value!r}") from error
    if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
        raise ValueError(f"{key} is no amount: {value!r}")
    numerator, denominator = value.as_integer_ratio()
    units, rest = divmod(numerator * UNIT, denominator)
    if rest:
        raise ValueError(f"{key} has more than 30 places: {value}")
    return units


def signed(units: int) -> str:
    return f"-{text(-units)}" if units < 0 else text(units)


def read_export(path: Path, usdc: str) -> OldState:
    if usdc == LEDGER:
        raise ValueError(f"the USDC contract must be distinct from {LEDGER}")
    reader, state = ExportReader(path), OldState(usdc)
    digest, last = hashlib.sha256(), ""
    with reader.file:
        for name, value in reader.fields():
            if name != "genesis":
                state.head[name] = value
                continue
            if not isinstance(value, dict) or value.keys() != {"key", "value"}:
                raise ValueError(f"an entry of genesis needs a key and a value: {value!r}")
            key = value["key"]
            if key <= last:
                raise ValueError(f"the state is not sorted, or has a key twice: {key}")
            last = key
            entry = json.dumps([key, value["value"]], default=str, separators=(",", ":"))
            digest.update(entry.encode() + b"\n")
            state.add(key, value["value"])
    state.sha256, state.state_sha256 = reader.sha256.hexdigest(), digest.hexdigest()
    return state


def _next_header(response: dict[str, Any]) -> tuple[dict, str]:
    if not isinstance(response, dict) or response.get("error") is not None:
        raise ValueError("the RPC failed to return the next block")
    try:
        header = response["result"]["block"]["header"]
        return header, header["last_block_id"]["hash"]
    except (KeyError, TypeError) as error:
        raise ValueError("the next block has no header or previous block ID") from error


def prove_height(state: OldState, next_block: dict[str, Any]) -> dict[str, Any]:
    """The source of the snapshot, as the block after the export states it."""
    height, app_hash = state.head.get("number"), state.head.get("hash")
    if type(height) is not int or height < 1 or not isinstance(app_hash, str) or not app_hash.strip():
        raise ValueError(
            "the export names no height or no hash. Use export_state.py of the old node"
        )
    header, block_hash = _next_header(next_block)
    if header.get("height") != str(height + 1):
        raise ValueError(f"the export is of height {height}, so give block {height + 1}")
    if not isinstance(header.get("app_hash"), str) or header["app_hash"].lower() != app_hash.lower():
        raise ValueError(f"the chain had another state after block {height} than this export")
    source = snapshot_source(
        {"chain_id": header.get("chain_id"), "height": height, "block_hash": block_hash}
    )
    return source | {"block_hash": block_hash.lower()}


def return_deposits(balances: dict[str, int], deposits: dict[str, int]) -> dict[str, int]:
    """The deposits of the validators are in the balance of the contract that kept them."""
    if not deposits:
        return balances
    balances = balances.copy()
    balances[ESCROW] = balances.get(ESCROW, 0) - sum(deposits.values())
    if balances[ESCROW] < 0:
        raise ValueError(f"the deposits are more than {ESCROW} holds")
    for owner, deposit in deposits.items():
        if deposit < 0:
            raise ValueError(f"negative deposit for {owner}")
        balances[owner] = balances.get(owner, 0) + deposit
    return balances


def split_negative(balances: dict[str, int]) -> tuple[dict[str, int], dict[str, str]]:
    negative = {name: signed(units) for name, units in sorted(balances.items()) if units < 0}
    return {name: units for name, units in balances.items() if units > 0}, negative


def contract_rows(state: OldState, rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Every holder that is a contract, or no key and so nobody's address."""
    return [
        {
            "name": row["address"],
            "deployed": "__code__" in state.contracts.get(row["address"], {}),
            "owner": state.contracts.get(row["address"], {}).get("__owner__"),
            "developer": state.contracts.get(row["address"], {}).get("__developer__"),
            "XIAN": row["XIAN"],
            "USDC": row["USDC"],
        }
        for row in rows
        if row["address"] in state.contracts or len(row["address"]) != KEY_LENGTH
    ]


def active_streams(state: OldState) -> list[dict[str, Any]]:
    return [
        {"id": name} | {key: stream.get(key) for key in STREAM_FIELDS}
        for name, stream in sorted(state.streams.items())
        if stream.get("status") == "active"
    ]


def convert(state: OldState, source: dict[str, Any]) -> dict[str, dict]:
    """The snapshot and its report."""
    if "__code__" not in state.contracts.get(state.usdc, {}):
        raise ValueError(f"{state.usdc} is not deployed on the old network")
    ledger = sum(state.balances["XIAN"].values())
    refunded = return_deposits(state.balances["XIAN"], state.deposits)
    held, negative = {}, {}
    for asset, balances in (state.balances | {"XIAN": refunded}).items():
        held[asset], negative[asset] = split_negative(balances)
    rows = [
        {"address": name} | {asset: text(held[asset].get(name, 0)) for asset in held}
        for name in sorted(held["XIAN"].keys() | held["USDC"].keys())
    ]
    return {
        "snapshot": {
            "schema": SCHEMA,
            "source": source,
            "totals": {asset: text(sum(balances.values())) for asset, balances in held.items()},
            "balances": rows,
        },
        "snapshot_report": {
            "source": source,
            "export": {
                "sha256": state.sha256,
                "state_sha256": state.state_sha256,
                "app_hash": state.head["hash"],
            },
            "supply": {
                "balances": signed(ledger),
                "stated_by_the_contract": state.total_supply and signed(state.total_supply),
                "new_network": str(SUPPLY),
                "balances_minus_new": signed(ledger - SUPPLY * UNIT),
            },
            "negative_balances": negative,
            "contracts": contract_rows(state, rows),
            "masternode_deposits": {
                owner: text(deposit) for owner, deposit in sorted(state.deposits.items())
            },
            "active_streams": active_streams(state),
            "approvals_not_carried": state.approvals,
        },
    }


def _run(args: argparse.Namespace) -> dict[str, dict]:
    state = read_export(args.export, args.usdc_contract)
    if args.sha256 is not None and args.sha256.lower() != state.sha256:
        raise ValueError(f"the export has another SHA-256: {state.sha256}")
    return convert(state, prove_height(state, read_unique_json(args.next_block)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--export", type=Path, required=True, help="exported_state.json")
    parser.add_argument(
        "--next-block",
        type=Path,
        required=True,
        help="reply to /block?height=<height + 1>",
    )
    parser.add_argument("--usdc-contract", required=True, help="name of the old USDC contract")
    parser.add_argument("--sha256", help="refuse an export with another hash")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with read_launch_files(args.export.parent, args.next_block.parent):
            documents = _run(args)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    # Stream fields can contain plain fractional numbers read as Decimal.
    publish_documents(args.output_dir, documents, default=str, review=SNAPSHOT)
    report = documents["snapshot_report"]
    print(json.dumps({key: report[key] for key in ("source", "export", "supply")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
