"""Canonical native-token accounts must remain spendable by their signing key."""

import os
from decimal import Decimal
from pathlib import Path

import pytest
from contracting.local import ContractingClient

ROOT = Path(
    os.environ.get("XIAN_CONFIGS_SOURCE_ROOT", Path(__file__).resolve().parents[1])
)
SOURCE = (ROOT / "contracts" / "currency.s.py").read_text()
FOUNDER_ARGS = {"initial_balances": {"founder": "11111111.1"}}
KEY = "ab" * 32
BAD_KEYS = [KEY.upper(), KEY[:32] + KEY[32:].upper(), " " + KEY, KEY + "\n"]


@pytest.fixture
def client(tmp_path):
    client = ContractingClient(storage_home=tmp_path)
    client.flush()
    return client


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        ({}, "missing required argument 'initial_balances'"),
        ({**FOUNDER_ARGS, "vk": "alice"}, "unexpected keyword argument 'vk'"),
        ({**FOUNDER_ARGS, "token_metadata": {}}, "unexpected keyword argument 'token_metadata'"),
    ],
)
def test_genesis_requires_only_initial_balances(client, arguments, error):
    with pytest.raises(TypeError, match=error):
        client.submit(SOURCE, name="currency", constructor_args=arguments)


@pytest.mark.parametrize("recipient", BAD_KEYS)
def test_transfer_rejects_a_hex_spelling_that_the_signer_cannot_spend(
    client, recipient
):
    client.submit(SOURCE, name="currency", constructor_args=FOUNDER_ARGS)
    token = client.get_contract_proxy("currency")

    with pytest.raises(AssertionError, match="canonical lowercase"):
        token.transfer(amount=1, to=recipient, signer="founder")

    assert token.balance_of(address=recipient) == 0
    assert token.balance_of(address="founder") == Decimal("11111111.1")


@pytest.mark.parametrize("recipient", BAD_KEYS)
def test_transfer_from_rejects_noncanonical_hex_without_spending_approval(
    client, recipient
):
    client.submit(SOURCE, name="currency", constructor_args=FOUNDER_ARGS)
    token = client.get_contract_proxy("currency")
    token.approve(amount=2, to="spender", signer="founder")

    with pytest.raises(AssertionError, match="canonical lowercase"):
        token.transfer_from(
            amount=1, to=recipient, main_account="founder", signer="spender"
        )

    assert token.approvals["founder", "spender"] == 2
    assert token.balance_of(address=recipient) == 0
    assert token.balance_of(address="founder") == Decimal("11111111.1")


def test_blank_recipient_cannot_consume_a_delegated_payment(client):
    client.submit(SOURCE, name="currency", constructor_args=FOUNDER_ARGS)
    token = client.get_contract_proxy("currency")
    token.approve(amount=2, to="spender", signer="founder")
    with pytest.raises(AssertionError, match="non-empty"):
        token.transfer_from(amount=1, to=" \t ", main_account="founder", signer="spender")
    assert token.approvals["founder", "spender"] == 2
    assert token.balance_of(address="founder") == Decimal("11111111.1")


@pytest.mark.parametrize(
    "recipient", ["", " \t ", *BAD_KEYS, "invalid:key", "invalid.key", "é" * 247]
)
def test_genesis_checks_every_recipient(client, recipient):
    with pytest.raises(
        AssertionError, match="non-empty|canonical lowercase|separator|key limit"
    ):
        client.submit(
            SOURCE,
            name="currency",
            constructor_args={"initial_balances": {"valid": 2, recipient: "1"}},
        )


def test_genesis_accepts_exact_storage_limit_and_fractional_supply(client):
    account = "é" * 246 + "x"
    assert len(("currency.balances:" + account).encode()) == 511
    client.submit(
        SOURCE,
        name="currency",
        constructor_args={"initial_balances": {account: "0.5", "empty": 0}},
    )
    token = client.get_contract_proxy("currency")
    assert token.balance_of(address=account) == Decimal("0.5")
    assert token.balance_of(address="empty") == 0
    assert token.metadata["total_supply"] == Decimal("0.5")


@pytest.mark.parametrize("recipient", ["invalid:key", "invalid.key"])
def test_account_validator_rejects_reserved_storage_separators(client, recipient):
    client.submit(SOURCE, name="currency", constructor_args=FOUNDER_ARGS)
    token = client.get_contract_proxy("currency")
    with pytest.raises(AssertionError, match="storage separator"):
        token.validate_account(account=recipient)


@pytest.mark.parametrize("recipient", [KEY, "dao", "con_" + "g" * 60])
def test_transfers_preserve_valid_keys_and_named_destinations(client, recipient):
    client.submit(SOURCE, name="currency", constructor_args=FOUNDER_ARGS)
    token = client.get_contract_proxy("currency")
    before = token.balance_of(address=recipient)
    token.transfer(amount=1, to=recipient, signer="founder")
    assert token.balance_of(address=recipient) == before + 1


@pytest.mark.parametrize("reward_key", ["r" * 494, "é" * 247])
def test_active_validator_cannot_poison_all_fee_rewards_with_an_oversized_key(
    client, reward_key
):
    contracts = ROOT / "contracts"
    for name, args in [
        ("currency", FOUNDER_ARGS),
        ("dao", {}),
        ("rewards", {}),
        ("chi_cost", {"initial_rate": 20}),
        ("validator_penalties", {}),
        (
            "validators",
            {
                "genesis_nodes": [KEY],
                "genesis_registration_fee": 1000,
            },
        ),
    ]:
        client.submit(
            (contracts / f"{name}.s.py").read_text(), name=name, constructor_args=args
        )
    validators = client.get_contract_proxy("validators")

    with pytest.raises(AssertionError, match="storage key limit"):
        validators.update_profile(reward_key=reward_key, signer=KEY)

    assert validators.get_validator(account=KEY)["reward_key"] == KEY


def test_only_account_proofs_can_grant_third_party_allowances(client):
    client.submit(SOURCE, name="currency", constructor_args={"initial_balances": {KEY: 100}})
    token = client.get_contract_proxy("currency")
    assert "approve_from_authorizer" not in dir(token)
    assert "set_permit_authorizer" not in dir(token)
    assert token.metadata["permit_authorizer"] is None
    token.approve(amount=1, to="spender", signer=KEY)
    assert token.approvals[KEY, "spender"] == 1
