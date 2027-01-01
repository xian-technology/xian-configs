"""The mainnet allocation file is the only input of the migrated balances.

Every entry must reach genesis exactly as written, or the sync must refuse it.
"""

import importlib.util
import json
import os
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

ROOT = Path(
    os.environ.get("XIAN_CONFIGS_SOURCE_ROOT", Path(__file__).absolute().parents[1])
)
SPEC = importlib.util.spec_from_file_location(
    "sync_mainnet_allocations", ROOT / "scripts" / "sync-mainnet-allocations.py"
)
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)

KEY = "ab" * 32
HEADER = (
    '{"schema": "xian.mainnet_allocations.v1", "schema_version": 1, '
    '"network": "mainnet", "chain_id": "xian-mainnet-1", '
)


def _write(tmp_path: Path, balances_json: str) -> Path:
    path = tmp_path / "mainnet_allocations.json"
    path.write_text(HEADER + '"currency": {"balances": ' + balances_json + "}}")
    return path


def test_exact_decimal_strings_are_kept_digit_for_digit(tmp_path):
    amount = "123456789012345678901234567890.123456789012345678901234567890"
    path = _write(
        tmp_path, json.dumps({KEY: amount, "dao": "0.000000000000000000000000000001"})
    )

    assert sync.load_allocation_balances(path) == {
        KEY: amount,
        "dao": "0.000000000000000000000000000001",
    }


@pytest.mark.parametrize(
    "balances_json",
    (
        # The same holder twice: json.loads would silently keep the last entry.
        f'{{"{KEY}": "1", "{KEY}": "2"}}',
        # A JSON number is parsed as a float and rounded before it is checked.
        f'{{"{KEY}": 12345678901234567.123456789}}',
        # The VM keeps 30 fractional digits; genesis would refuse this later.
        f'{{"{KEY}": "1.0000000000000000000000000000001"}}',
        f'{{"{KEY}": "-1"}}',
        f'{{"{KEY}": "1e6"}}',
        f'{{"{KEY}": " 5"}}',
        # Keys only spend from their canonical lowercase spelling.
        f'{{"{KEY.upper()}": "1"}}',
        f'{{"0x{KEY}": "1"}}',
        f'{{"{KEY[:-1]}": "1"}}',
        f'{{"{KEY[:32]}": "1"}}',
        '{"": "1"}',
        # Not deployed at genesis: whoever first submits con_pairs owns it.
        '{"con_pairs": "1"}',
    ),
    ids=(
        "duplicate-holder",
        "json-number",
        "31-fractional-digits",
        "negative",
        "exponent",
        "whitespace",
        "uppercase-key",
        "0x-key",
        "short-key",
        "half-key",
        "empty-account",
        "undeployed-user-contract",
    ),
)
def test_entries_that_would_not_reach_genesis_exactly_are_refused(
    tmp_path, balances_json
):
    path = _write(tmp_path, balances_json)

    with pytest.raises(ValueError):
        sync.load_allocation_balances(path)


@pytest.mark.parametrize(
    "replace",
    (
        ('"chain_id": "xian-mainnet-1"', '"chain_id": "xian-mainnet-2"'),
        (
            f'"currency": {{"balances": {{"{KEY}": "1"}}}}',
            '"currency": {"balances": {}}',
        ),
        (
            f'"currency": {{"balances": {{"{KEY}": "1"}}}}',
            f'"currency": {{"balances": ["{KEY}"]}}',
        ),
        (f'"{KEY}": "1"', f'"{KEY}": "0"'),
    ),
    ids=("other-chain", "no-holders", "holder-list", "zero-supply"),
)
def test_a_file_for_another_chain_or_without_supply_is_refused(tmp_path, replace):
    path = _write(tmp_path, json.dumps({KEY: "1"}))
    path.write_text(path.read_text().replace(*replace))

    with pytest.raises(ValueError):
        sync.load_allocation_balances(path)


def test_a_single_holder_of_one_token_is_a_valid_allocation(tmp_path):
    path = _write(tmp_path, json.dumps({KEY: "1"}))

    assert sync.load_allocation_balances(path) == {KEY: "1"}


@pytest.mark.parametrize(
    "balances",
    (
        {KEY: "1" + "0" * 61},
        {KEY: "9" * 61 + "." + "9" * 30, "dao": "0." + "0" * 29 + "1"},
    ),
    ids=("balance-overflow", "supply-overflow"),
)
def test_allocations_that_overflow_genesis_are_refused(tmp_path, balances):
    path = _write(tmp_path, json.dumps(balances))

    with pytest.raises(ValueError, match="total supply exceeds the VM decimal range"):
        sync.load_allocation_balances(path)


def test_maximum_representable_allocation_is_valid(tmp_path):
    balances = {KEY: "9" * 61 + "." + "9" * 30}
    path = _write(tmp_path, json.dumps(balances))

    assert sync.load_allocation_balances(path) == balances


def test_the_bundle_receives_the_allocation_text_unchanged():
    bundle = json.loads((ROOT / "contracts" / "contracts_mainnet.json").read_text())
    balances = {KEY: "0.100000000000000000000000000000", "dao": "7"}

    expected = sync.expected_bundle_payload(bundle, balances)

    assert (
        sync.currency_contract(expected)["constructor_args"]["initial_balances"]
        == balances
    )


def test_allocation_total_is_exact_independent_of_decimal_context():
    balances = {
        KEY: "123456789012345678901234567890.123456789012345678901234567890",
        "dao": "0.000000000000000000000000000001",
    }
    expected = Decimal("123456789012345678901234567890.123456789012345678901234567891")

    with localcontext() as context:
        context.prec = 6
        assert sync.allocation_total(balances) == expected
        assert sync.allocation_total(dict(reversed(list(balances.items())))) == expected


@pytest.mark.parametrize("version", [True, 1.0, "1"])
def test_allocation_schema_version_must_be_an_integer(tmp_path, version):
    path = _write(tmp_path, json.dumps({KEY: "1"}))
    payload = json.loads(path.read_text())
    payload["schema_version"] = version
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="schema_version"):
        sync.load_allocation_balances(path)


@pytest.mark.parametrize("inside_currency", [False, True])
def test_extra_asset_balances_cannot_be_silently_discarded(tmp_path, inside_currency):
    path = _write(tmp_path, json.dumps({KEY: "1"}))
    payload = json.loads(path.read_text())
    target = payload["currency"] if inside_currency else payload
    target["usdc"] = {"balances": {KEY: "1.000001"}}
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="usdc"):
        sync.load_allocation_balances(path)


def test_failed_bundle_sync_keeps_the_reviewed_contracts(tmp_path, monkeypatch, file_limit):
    path = tmp_path / "contracts_mainnet.json"
    original = sync.BUNDLE_PATH.read_bytes()
    path.write_bytes(original)
    monkeypatch.setattr(sync, "BUNDLE_PATH", path)
    monkeypatch.setattr(sync, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync.sys, "argv", ["sync-mainnet-allocations.py"])
    with file_limit(4096), pytest.raises(OSError):
        sync.main()
    assert path.read_bytes() == original


def test_sync_refuses_duplicate_custody_keys_without_rewriting(tmp_path, monkeypatch):
    path = tmp_path / "contracts_mainnet.json"
    original = '{"contracts":[{"name":"currency"}],"account_registry":{"records":{' + (
        f'"{KEY}":{{}},"{KEY}":{{}}' + "}}}"
    )
    path.write_text(original)
    monkeypatch.setattr(sync, "BUNDLE_PATH", path)
    monkeypatch.setattr(sync, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync.sys, "argv", ["sync-mainnet-allocations.py"])
    with pytest.raises(ValueError, match="duplicate key"):
        sync.main()
    assert path.read_text() == original


@pytest.mark.parametrize("contracts", [None, [], [{"name": "currency"}, {"name": "currency"}]])
def test_sync_requires_a_unique_currency_constructor(contracts):
    with pytest.raises(ValueError, match="currency|contracts list"):
        sync.expected_bundle_payload({"contracts": contracts}, {KEY: "1"})


@pytest.mark.parametrize("account", [KEY, KEY.upper()])
def test_sync_cannot_publish_an_invalid_registry(tmp_path, monkeypatch, account):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"records": {account: {"private_key": "fixture-only"}}}))
    monkeypatch.setattr(sync, "REGISTRY_PATH", path)
    with pytest.raises(ValueError, match="public record" if account == KEY else "account"):
        sync.expected_bundle_payload({"contracts": [{"name": "currency"}]}, {KEY: "1"})


def test_sync_check_detects_registry_policy_type_drift(tmp_path, monkeypatch):
    registry = tmp_path / "mainnet_account_registry.json"
    approved = {"policy": {"version": 2, "transition_chi": 4096}, "records": {}}
    registry.write_text(json.dumps(approved))
    bundle = tmp_path / "contracts_mainnet.json"
    initial = json.loads(sync.BUNDLE_PATH.read_text())
    initial["account_registry"] = {"policy": {"version": 2, "transition_chi": 4096.0}, "records": {}}
    bundle.write_text(json.dumps(initial))
    monkeypatch.setattr(sync, "BUNDLE_PATH", bundle)
    monkeypatch.setattr(sync, "REGISTRY_PATH", registry)
    monkeypatch.setattr(sync, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync.sys, "argv", ["sync-mainnet-allocations.py", "--check"])
    with pytest.raises(SystemExit, match="stale"):
        sync.main()
    monkeypatch.setattr(sync.sys, "argv", ["sync-mainnet-allocations.py"])
    assert sync.main() == 0
    repaired = json.loads(bundle.read_text())
    assert type(repaired["account_registry"]["policy"]["transition_chi"]) is int
    monkeypatch.setattr(sync.sys, "argv", ["sync-mainnet-allocations.py", "--check"])
    repaired["account_registry"] = json.loads(json.dumps(approved, sort_keys=True))
    bundle.write_text(json.dumps(repaired))
    assert sync.main() == 0
