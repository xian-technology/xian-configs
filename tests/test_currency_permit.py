"""Registered account permits through the public SDK and the actual genesis contracts."""

from pathlib import Path

import pytest
from contracting.local import ContractingClient
from xian_py.account_master import account_backup_from_master, create_account_master
from xian_py.hybrid import HybridWallet
from xian_runtime_types.time import Datetime

CHAIN = "local-permit"
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
DEADLINE = "2099-01-01 00:00:00"


@pytest.fixture
def accounts(tmp_path):
    master = create_account_master(CHAIN, policy_version=2)
    wallet = HybridWallet(account_backup_from_master(master, "active"))
    client = ContractingClient(storage_home=tmp_path, environment={"chain_id": CHAIN})
    try:
        client.submit(
            (CONTRACTS / "currency.s.py").read_text(),
            name="currency",
            constructor_args={"initial_balances": {wallet.public_key: 1000}},
        )
        client.raw_driver.set(
            "_accounts.policy", {"version": 2, "transition_chi": 4096}
        )
        client.raw_driver.set(
            "_accounts.records:" + wallet.public_key, wallet.public_record
        )
        client.raw_driver.commit()
        yield client, wallet, client.get_contract_proxy("currency")
    finally:
        client.close()


def test_permit(accounts):
    _, wallet, token = accounts
    args = dict(spender="dex", amount="1.50", deadline=DEADLINE, nonce=0)
    proof = wallet.sign_permit(**args)
    token.permit(owner=wallet.public_key, signature=proof, signer="relay", **args)
    assert token.permit_nonces[wallet.public_key] == 1
    token.transfer_from(
        main_account=wallet.public_key, amount=1, to="bob", signer="dex"
    )
    assert str(token.approvals[wallet.public_key, "dex"]) == "0.5"
    with pytest.raises(AssertionError, match="nonce"):
        token.permit(owner=wallet.public_key, signature=proof, signer="relay", **args)


@pytest.mark.parametrize(
    "change",
    [
        "ed",
        "pq",
        "epoch",
        "rotation",
        "policy",
        "absent",
        "spender",
        "amount",
        "context",
        "deadline",
        "chain",
        "token",
        "owner",
        "legacy",
    ],
)
def test_invalid_proof_preserves_allowance_and_nonce(accounts, change):
    from xian_accounts.hybrid import HEADER_BYTES

    client, wallet, token = accounts
    owner = wallet.public_key
    args = dict(spender="dex", amount=10, deadline=DEADLINE, nonce=0)
    token.approve(amount=4, to="dex", signer=owner)
    proof = wallet.sign_permit(
        **args, token_contract="other" if change == "token" else "currency"
    )
    if change == "chain":
        args["environment"] = {"chain_id": "other"}
    if change in {"ed", "pq"}:
        data = bytearray.fromhex(proof)
        data[HEADER_BYTES if change == "ed" else -1] ^= 1
        proof = data.hex()
    if change == "legacy":
        proof = "aa" * 64
    if change == "owner":
        owner = "cc" * 32
        client.raw_driver.set("_accounts.records:" + owner, wallet.public_record)
    if change == "epoch":
        client.raw_driver.set(
            "_accounts.records:" + owner, {**wallet.public_record, "epoch": 1}
        )
    if change == "rotation":
        client.raw_driver.set(
            "_accounts.records:" + owner, create_account_master(CHAIN)["record"]
        )
    if change == "policy":
        client.raw_driver.set(
            "_accounts.policy", {"version": 3, "transition_chi": 4096}
        )
    if change == "absent":
        client.raw_driver.delete("_accounts.records:" + owner)
    client.raw_driver.commit()
    overrides = {
        "spender": "other",
        "amount": 11,
        "context": "other",
        "deadline": "2098-01-01 00:00:00",
    }
    if change in overrides:
        args[change] = overrides[change]
    with pytest.raises(AssertionError, match="Invalid account permit"):
        token.permit(owner=owner, signature=proof, signer="dex", **args)
    assert token.quick_read("permit_nonces", owner) is None
    assert token.approvals[wallet.public_key, "dex"] == 4


@pytest.fixture
def settlement(accounts):
    client, _, _ = accounts
    source = (
        CONTRACTS.parents[1]
        / "xian-py/examples/x402_exact/contracts/x402_settlement.s.py"
    )
    client.submit(source.read_text(), name="con_x402_settlement")
    return client.get_contract_proxy("con_x402_settlement")


def payment(wallet, asset, *, payment_id=None, nonce=0):
    from xian_py.x402 import XianX402PaymentRequirement, sign_xian_x402_payment

    requirement = XianX402PaymentRequirement(
        network="xian:" + CHAIN,
        asset=asset,
        amount=2,
        pay_to="seller",
        resource="https://example.test/data",
    )
    signed = sign_xian_x402_payment(
        requirement,
        wallet,
        deadline=DEADLINE,
        payment_id=payment_id,
        permit_nonce=nonce,
    )
    return dict(
        token_contract=asset,
        payer=wallet.public_key,
        pay_to="seller",
        amount=2,
        amount_text="2",
        resource=signed.resource,
        payment_id=signed.payment_id,
        deadline=DEADLINE,
        permit_signature=signed.signature,
        permit_nonce=signed.permit_nonce,
        network=requirement.network,
    )


@pytest.mark.parametrize("asset", ["currency", "con_shop"])
def test_x402_settles_once_and_rolls_back_bad_payments(
    accounts, factory, settlement, asset
):
    _, wallet, currency = accounts
    token = currency if asset == "currency" else factory(asset, enable_permits=True)
    kwargs = payment(wallet, asset)
    assert settlement.supports_token(token_contract=asset)
    with pytest.raises(AssertionError, match="Invalid account permit"):
        settlement.settle(**{**kwargs, "pay_to": "other"}, signer="relay")
    assert token.quick_read("permit_nonces", wallet.public_key) is None
    balance = token.balance_of(address=wallet.public_key)
    token.transfer(amount=balance, to="bob", signer=wallet.public_key)
    with pytest.raises(AssertionError, match="Not enough"):
        settlement.settle(**kwargs, signer="relay")
    assert token.quick_read("permit_nonces", wallet.public_key) is None
    assert (
        token.quick_read("approvals", wallet.public_key, "con_x402_settlement") is None
    )
    token.transfer(amount=balance, to=wallet.public_key, signer="bob")
    settlement.settle(**kwargs, signer="relay")
    assert token.balance_of(address="seller") == 2
    assert token.permit_nonces[wallet.public_key] == 1
    assert token.approvals[wallet.public_key, "con_x402_settlement"] == 0
    with pytest.raises(AssertionError, match="already been settled"):
        settlement.settle(**kwargs, signer="relay")
    next_payment = payment(wallet, asset, nonce=token.permit_nonces[wallet.public_key])
    settlement.settle(**next_payment, signer="relay")
    assert token.balance_of(address="seller") == 4
    assert token.balance_of(address=wallet.public_key) == balance - 4
    assert token.permit_nonces[wallet.public_key] == 2


def test_x402_isolates_payments_and_permits_by_token(accounts, factory, settlement):
    _, wallet, currency = accounts
    shop = factory("con_shop", enable_permits=True)
    kwargs = payment(wallet, "con_shop")
    with pytest.raises(AssertionError, match="Invalid account permit"):
        settlement.settle(**dict(kwargs, token_contract="currency"), signer="relay")
    settlement.settle(**kwargs, signer="relay")
    assert currency.quick_read("permit_nonces", wallet.public_key) is None
    assert currency.balance_of(address="seller") == 0
    assert shop.balance_of(address="seller") == 2
    payment_id = kwargs["payment_id"]
    settlement.settle(
        **payment(wallet, "currency", payment_id=payment_id), signer="relay"
    )
    for asset in ("currency", "con_shop"):
        assert settlement.payments[asset, payment_id]["token_contract"] == asset


def test_x402_requires_a_permit_capable_token(accounts, factory, settlement):
    _, wallet, _ = accounts
    token = factory("con_plain")
    assert not settlement.supports_token(token_contract="con_absent")
    assert not settlement.supports_token(token_contract="con_plain")
    with pytest.raises(AssertionError, match="XSC-002"):
        settlement.settle(**payment(wallet, "con_plain"), signer="relay")
    assert token.balance_of(address=wallet.public_key) == 20


def test_contextual_permit_cannot_be_submitted_directly(accounts):
    _, wallet, token = accounts
    args = dict(spender="dex", amount=1, deadline=DEADLINE, nonce=0, context="order")
    proof = wallet.sign_permit(**args)
    with pytest.raises(AssertionError, match="Only the spender"):
        token.permit(owner=wallet.public_key, signature=proof, signer="relay", **args)
    assert token.quick_read("permit_nonces", wallet.public_key) is None
    token.permit(owner=wallet.public_key, signature=proof, signer="dex", **args)
    assert token.approvals[wallet.public_key, "dex"] == 1


def test_zero_permit_cancels_an_allowance(accounts):
    _, wallet, token = accounts
    token.approve(amount=4, to="dex", signer=wallet.public_key)
    args = dict(spender="dex", amount=0, deadline=DEADLINE, nonce=0)
    token.permit(
        owner=wallet.public_key,
        signature=wallet.sign_permit(**args),
        signer="relay",
        **args,
    )
    assert token.approvals[wallet.public_key, "dex"] == 0
    assert token.permit_nonces[wallet.public_key] == 1


@pytest.mark.parametrize("block_time", [Datetime(2001, 1, 1), Datetime(2001, 1, 2)])
def test_expired_permit_leaves_nonce_available(accounts, block_time):
    _, wallet, token = accounts
    args = dict(spender="dex", amount=1, deadline="2001-01-01 00:00:00", nonce=0)
    with pytest.raises(AssertionError, match="expired"):
        token.permit(
            owner=wallet.public_key,
            signature=wallet.sign_permit(**args),
            signer="relay",
            environment={"chain_id": CHAIN, "now": block_time},
            **args,
        )
    assert token.quick_read("permit_nonces", wallet.public_key) is None


@pytest.fixture
def factory(accounts):
    client, wallet, _ = accounts
    client.submit((CONTRACTS / "token_factory.s.py").read_text(), name="token_factory")
    creator = client.get_contract_proxy("token_factory")

    def create(name, **options):
        creator.create_token(
            token_contract=name,
            token_name="Example",
            token_symbol="EX",
            initial_supply=20,
            signer=wallet.public_key,
            **options,
        )
        return client.get_contract_proxy(name)

    return create


@pytest.mark.parametrize("options", [{}, {"enable_permits": False}])
def test_plain_factory_token_omits_permit_code(accounts, factory, options):
    client, wallet, _ = accounts
    token = factory("con_plain", **options)
    source = client.raw_driver.get("con_plain.__source__")
    assert "permit" not in source and "verify_account" not in source
    token.approve(to="dex", amount=2, signer=wallet.public_key)
    token.transfer_from(
        main_account=wallet.public_key, amount=2, to="bob", signer="dex"
    )
    assert token.balance_of(address="bob") == 2


@pytest.mark.parametrize("value", [1, "false", None])
def test_factory_requires_explicit_boolean(accounts, factory, value):
    with pytest.raises(AssertionError, match="enable_permits"):
        factory("con_invalid", enable_permits=value)
    assert accounts[0].raw_driver.get("con_invalid.__source__") is None


def test_factory_permit_is_bound_to_one_token(accounts, factory):
    _, wallet, currency = accounts
    first = factory("con_first", enable_permits=True)
    second = factory("con_second", enable_permits=True)
    owner = wallet.public_key
    terms = dict(spender="dex", amount="3.00", deadline=DEADLINE, nonce=0)
    proof = wallet.sign_permit(token_contract="con_first", **terms)
    relay = dict(owner=owner, signature=proof, signer="relay", **terms)
    for wrong_token in (second, currency):
        with pytest.raises(AssertionError, match="Invalid account permit"):
            wrong_token.permit(**relay)
        assert wrong_token.quick_read("permit_nonces", owner) is None
    first.approve(to="dex", amount=9, signer=owner)
    first.permit(**relay)
    assert first.approvals[owner, "dex"] == 3
    assert first.permit_nonces[owner] == 1
    with pytest.raises(AssertionError, match="nonce"):
        first.permit(**relay)
    first.transfer_from(main_account=owner, amount=3, to="bob", signer="dex")
    assert first.balance_of(address="bob") == 3
    assert first.approvals[owner, "dex"] == 0
    contextual = dict(terms, context="order-1")
    proof = wallet.sign_permit(token_contract="con_second", **contextual)
    with pytest.raises(AssertionError, match="Only the spender"):
        second.permit(owner=owner, signature=proof, signer="relay", **contextual)
    second.permit(owner=owner, signature=proof, signer="dex", **contextual)
    assert second.permit_nonces[owner] == 1
    assert second.approvals[owner, "dex"] == 3


@pytest.mark.parametrize("spender", ["", "AA" * 32, "dex:pool", "dex.pool"])
def test_factory_permit_validates_spender_before_approval(accounts, factory, spender):
    _, wallet, _ = accounts
    token = factory("con_example", enable_permits=True)
    with pytest.raises(
        AssertionError, match="non-empty|canonical|Invalid permit spender"
    ):
        token.permit(
            owner=wallet.public_key,
            spender=spender,
            amount=1,
            deadline=DEADLINE,
            nonce=0,
            signature="00",
            signer="relay",
        )
    assert token.quick_read("permit_nonces", wallet.public_key) is None


@pytest.mark.parametrize("surcharge, deduction", [(1, 0), (0, 1)])
def test_x402_requires_exact_debit_and_credit(
    accounts, settlement, surcharge, deduction
):
    client, wallet, _ = accounts
    # An interface match alone cannot establish the transfer amounts.
    client.submit(
        f"""
balances = Hash(default_value=0)
nonces = Hash(default_value=0)

@construct
def seed():
    balances[ctx.caller] = 10

@export
def permit(owner: str, spender: str, amount: Any, deadline: str, nonce: int,
           signature: str, context: str = ""):
    nonces[owner] = nonce + 1

@export
def transfer_from(amount: decimal, to: str, main_account: str):
    balances[main_account] -= amount + {surcharge}
    balances[to] += amount - {deduction}

@export
def balance_of(address: str):
    return balances[address]
""",
        name="con_short",
        signer=wallet.public_key,
    )
    token = client.get_contract_proxy("con_short")
    kwargs = payment(wallet, "con_short")
    with pytest.raises(AssertionError, match="Incorrect payment amount"):
        settlement.settle(**kwargs, signer="relay")
    assert token.balance_of(address="seller") == 0
    assert token.balance_of(address=wallet.public_key) == 10
    assert token.quick_read("nonces", wallet.public_key) is None
    assert settlement.quick_read("payments", "con_short", kwargs["payment_id"]) is None
