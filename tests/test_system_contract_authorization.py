import json
import os
from decimal import ROUND_DOWN, Decimal, localcontext
from pathlib import Path

import pytest
from contracting.local import ContractingClient
from xian_runtime_types.time import Datetime

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS_DIR = Path(os.environ.get("XIAN_SYSTEM_CONTRACTS_ROOT", ROOT / "contracts"))
NODE1 = "a1" * 32
NODE2 = "b2" * 32
NODE3 = "c3" * 32
CANDIDATE = "d4" * 32
CURRENCY_ARGS = {
    "initial_balances": {
        "founder": "11111111.1",
        "team_lock": "66666666.6",
        "dao": "33333333.3",
    }
}
MAX_VALIDATOR_POWER = 10**12
MAX_TOTAL_VOTING_POWER = (2**63 - 1) // 8


@pytest.fixture
def client(tmp_path):
    storage_home = tmp_path / "xian"
    storage_home.mkdir(parents=True, exist_ok=True)

    client = ContractingClient(storage_home=storage_home)
    client.flush()
    return client


def submit_contract(
    client: ContractingClient,
    name: str,
    file_name: str,
    constructor_args=None,
    owner=None,
):
    if (
        name == "validators"
        and client.raw_driver.get("validator_penalties.__code__") is None
    ):
        client.submit(
            (CONTRACTS_DIR / "validator_penalties.s.py").read_text(),
            name="validator_penalties",
        )
    source = (CONTRACTS_DIR / file_name).read_text(encoding="utf-8")
    client.submit(
        source,
        name=name,
        constructor_args=constructor_args or {},
        owner=owner,
    )
    return client.get_contract_proxy(name)


NODES = [character * 64 for character in "12345"]
APPROVED_AT = Datetime(2027, 1, 1)
PAYABLE_AT = Datetime(2027, 1, 8)


@pytest.fixture
def treasury(client):
    """A payout of 100 XIAN to alice that four of five equal validators approved."""
    currency, validators, dao = _deploy_treasury(client)
    _approve_payout(client, validators)
    return currency, validators, dao


def _deploy_treasury(client):
    submit_contract(client, "time_checkpoints", "time_checkpoints.s.py")
    currency, validators = _deploy_validators(client, {"genesis_nodes": NODES})
    _keep_time(client, 1)
    return currency, validators, client.get_contract_proxy("dao")


def _keep_time(client, height, now=APPROVED_AT):
    client.get_contract_proxy("time_checkpoints").process_time_anchors(
        signer="__time_checkpoints__", environment={"block_num": height, "now": now}
    )


def _approve_payout(client, validators, amount=100, to="alice", next_block_at=APPROVED_AT):
    """Approve in block 2. Its successor has the given time."""
    at = {"environment": {"now": APPROVED_AT, "block_num": 2}}
    proposal = validators.propose_vote(
        type_of_vote="dao_payout",
        arg={"contract_name": "currency", "amount": amount, "to": to},
        signer=NODES[0],
        **at,
    )
    proposal_id = validators.total_votes.get()
    for node in NODES[1:4]:
        assert proposal["finalized"] is False
        proposal = validators.vote(proposal_id=proposal_id, vote="yes", signer=node, **at)
    assert proposal["status"] == "approved"
    _keep_time(client, 3, next_block_at)
    return proposal_id


def _pay(dao, now=PAYABLE_AT, proposal_id=1, signer="anyone"):
    return dao.pay(proposal_id=proposal_id, signer=signer, environment={"now": now})


def test_only_an_approved_vote_schedules_a_payout(client):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    dao = submit_contract(client, "dao", "dao.s.py")
    payment = {"contract_name": "currency", "amount": 10, "to": "alice"}

    for signer in ("alice", "governance"):
        with pytest.raises(AssertionError, match="Only validators"):
            dao.schedule_payout(proposal_id=1, args=payment, signer=signer)
    with pytest.raises(AssertionError, match="No waiting payout"):
        _pay(dao)


def test_a_payout_waits_seven_days_and_runs_once(treasury):
    currency, _, dao = treasury
    held = currency.balance_of(address="dao")
    assert dao.get_payout(proposal_id=1) == {
        "contract_name": "currency",
        "amount": 100,
        "to": "alice",
        "approved_height": 2,
        "payable_at": PAYABLE_AT,
        "status": "waiting",
    }

    with pytest.raises(AssertionError, match="seven days"):
        _pay(dao, Datetime(2027, 1, 7, 23, 59, 59))
    assert currency.balance_of(address="alice") == 0

    assert _pay(dao)["status"] == "paid"
    assert currency.balance_of(address="alice") == 100
    assert currency.balance_of(address="dao") == held - 100
    with pytest.raises(AssertionError, match="No waiting payout"):
        _pay(dao)
    with pytest.raises(AssertionError, match="No waiting payout"):
        dao.cancel_payout(proposal_id=1, signer=NODES[0])


def test_the_wait_starts_after_a_halt_and_not_before_it(client):
    # The first block after a halt can carry the time from before it.
    currency, validators, dao = _deploy_treasury(client)
    _approve_payout(client, validators, next_block_at=PAYABLE_AT)
    due = Datetime(2027, 1, 15)

    for early in (PAYABLE_AT, Datetime(2027, 1, 14, 23, 59, 59)):
        with pytest.raises(AssertionError, match="seven days"):
            _pay(dao, early)
    assert dao.get_payout(proposal_id=1)["payable_at"] == due
    _pay(dao, due)
    assert currency.balance_of(address="alice") == 100


def test_a_payout_cannot_run_in_the_block_of_its_approval(client):
    _, validators, dao = _deploy_treasury(client)
    at = {"environment": {"now": APPROVED_AT, "block_num": 2}}
    arg = {"contract_name": "currency", "amount": 100, "to": "alice"}
    validators.propose_vote(type_of_vote="dao_payout", arg=arg, signer=NODES[0], **at)
    for node in NODES[1:4]:
        validators.vote(proposal_id=1, vote="yes", signer=node, **at)

    assert dao.get_payout(proposal_id=1)["payable_at"] is None
    with pytest.raises(AssertionError, match="seven days"):
        _pay(dao)


def test_as_many_validators_as_could_reject_the_vote_can_cancel(treasury):
    currency, validators, dao = treasury
    # The rest removed them after the vote: they can still cancel.
    for member in (NODES[4], NODES[3]):
        validators.propose_vote(type_of_vote="remove_member", arg=member, signer=NODES[0])
        for node in NODES[1:4]:
            if validators.get_vote(proposal_id=validators.total_votes.get())["finalized"]:
                break
            validators.vote(
                proposal_id=validators.total_votes.get(), vote="yes", signer=node
            )
    assert validators.get_members() == NODES[:3]

    # One voted against the payout by not voting, the other had voted for it.
    assert dao.cancel_payout(proposal_id=1, signer=NODES[4])["status"] == "waiting"
    with pytest.raises(AssertionError, match="Already"):
        dao.cancel_payout(proposal_id=1, signer=NODES[4])
    with pytest.raises(AssertionError, match="Only validators"):
        dao.cancel_payout(proposal_id=1, signer="alice")
    assert dao.cancel_payout(proposal_id=1, signer=NODES[3])["status"] == "cancelled"

    with pytest.raises(AssertionError, match="No waiting payout"):
        _pay(dao)
    assert currency.balance_of(address="alice") == 0


def test_payouts_wait_and_are_cancelled_independently(client, treasury):
    currency, validators, dao = treasury
    validators.propose_vote(type_of_vote="remove_member", arg=NODES[4], signer=NODES[0])
    for node in NODES[1:4]:
        validators.vote(proposal_id=2, vote="yes", signer=node)
    second = _approve_payout(client, validators, amount=7, to="bob")

    # The removed validator had no vote on the second payout. One of four could
    # have rejected it, but only two of five the first.
    with pytest.raises(AssertionError, match="Only validators"):
        dao.cancel_payout(proposal_id=second, signer=NODES[4])
    assert dao.cancel_payout(proposal_id=second, signer=NODES[0])["status"] == "cancelled"
    assert dao.cancel_payout(proposal_id=1, signer=NODES[0])["status"] == "waiting"

    _pay(dao)
    assert currency.balance_of(address="alice") == 100
    assert currency.balance_of(address="bob") == 0


def test_a_payout_the_treasury_cannot_cover_keeps_waiting(client):
    currency, validators, dao = _deploy_treasury(client)
    held = currency.balance_of(address="dao")
    _approve_payout(client, validators, amount=held + 1)

    with pytest.raises(AssertionError, match="Not enough coins"):
        _pay(dao)
    currency.transfer(amount=1, to="dao", signer="founder")
    _pay(dao)
    assert currency.balance_of(address="alice") == held + 1


@pytest.mark.parametrize(
    ("owner", "message"), [("", "non-empty"), ("A" * 64, "canonical lowercase")]
)
def test_foundation_rejects_invalid_initial_owner(client, owner, message):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    with pytest.raises(AssertionError, match=message):
        submit_contract(client, "foundation", "foundation.s.py", {"vk": owner})


@pytest.mark.parametrize(
    ("owner", "message"), [("", "non-empty"), ("A" * 64, "canonical lowercase")]
)
def test_invalid_foundation_rotation_preserves_withdrawal_and_rotation(
    client, owner, message
):
    currency = submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    foundation = submit_contract(
        client, "foundation", "foundation.s.py", {"vk": "founder"}
    )
    currency.transfer(amount=20, to="foundation", signer="founder")

    with pytest.raises(AssertionError, match=message):
        foundation.change_owner(vk=owner, signer="founder")

    foundation.withdraw(amount=5, signer="founder")
    foundation.change_owner(vk=NODE1, signer="founder")
    with pytest.raises(AssertionError, match="Cannot send negative balances!"):
        foundation.withdraw(amount=0, signer=NODE1)
    with pytest.raises(AssertionError, match="Not owner"):
        foundation.withdraw(amount=1, signer=NODE1)
    with pytest.raises(AssertionError, match="pending owner"):
        foundation.accept_ownership(signer=NODE2)
    foundation.cancel_ownership_transfer(signer="founder")
    with pytest.raises(AssertionError, match="No pending"):
        foundation.accept_ownership(signer=NODE1)
    foundation.change_owner(vk=NODE1, signer="founder")
    foundation.accept_ownership(signer=NODE1)
    with pytest.raises(AssertionError, match="Not owner"):
        foundation.withdraw(amount=1, signer="founder")
    foundation.withdraw(amount=15, signer=NODE1)
    assert currency.balance_of(address="foundation") == 0
    assert currency.balance_of(address=NODE1) == 15


def test_rejected_foundation_nominations_preserve_pending_owner(client):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    foundation = submit_contract(client, "foundation", "foundation.s.py", {"vk": NODE1})
    assert foundation.change_owner(vk=NODE2, signer=NODE1) == NODE2

    with pytest.raises(AssertionError, match="Not owner"):
        foundation.change_owner(vk=NODE3, signer=NODE3)
    with pytest.raises(AssertionError, match="New owner must differ"):
        foundation.change_owner(vk=NODE1, signer=NODE1)
    with pytest.raises(AssertionError, match="reserved storage separator"):
        foundation.change_owner(vk="bad:account", signer=NODE1)

    assert foundation.get_pending_owner() == NODE2
    assert foundation.accept_ownership(signer=NODE2) == NODE2
    assert foundation.get_pending_owner() is None


@pytest.mark.parametrize("network", ["local", "local-matrict"])
def test_local_currency_distribution(client, network):
    bundle = json.loads((CONTRACTS_DIR / f"contracts_{network}.json").read_text())
    entry = next(c for c in bundle["contracts"] if c["name"] == "currency")
    assert set(entry["constructor_args"]) == {"initial_balances"}
    currency = submit_contract(
        client, "currency", "currency.s.py", entry["constructor_args"]
    )
    assert currency.balance_of(address=entry["local_founder_account"]) == Decimal(
        "11111111.1"
    )
    assert currency.balance_of(address="team_lock") == 0
    assert currency.balance_of(address="dao") == Decimal("99999999.9")
    assert currency.metadata["total_supply"] == 111111111


def test_currency_seed_uses_only_configured_genesis_balances(client):
    currency = submit_contract(
        client,
        "currency",
        "currency.s.py",
        {"initial_balances": {"alice": "1.25", "bob": "2.50", "dao": "3.75"}},
    )
    assert currency.balance_of(address="founder") == 0
    assert currency.balance_of(address="team_lock") == 0
    assert currency.balance_of(address="alice") == Decimal("1.25")
    assert currency.balance_of(address="bob") == Decimal("2.50")
    assert currency.balance_of(address="dao") == Decimal("3.75")
    assert currency.metadata["total_supply"] == Decimal("7.50")
    assert currency.metadata["operator"] is None
    assert "set_operator" not in dir(currency)


@pytest.mark.parametrize(
    ("balances", "error"),
    [
        ({}, "empty"),
        ({"alice": True}, "boolean"),
        ({"alice": 10, "bob": "-1"}, "negative"),
        ({"alice": 0}, "positive"),
    ],
)
def test_currency_seed_rejects_invalid_balances(client, balances, error):
    with pytest.raises(AssertionError, match=error):
        submit_contract(
            client, "currency", "currency.s.py", {"initial_balances": balances}
        )


def test_currency_display_metadata_is_governed(client):
    currency = submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    for key in (
        "token_name",
        "token_symbol",
        "token_logo_url",
        "token_logo_svg",
        "token_website",
    ):
        with pytest.raises(AssertionError, match="governance"):
            currency.change_metadata(key=key, value="bad", signer="team_lock")
        currency.change_metadata(key=key, value="new", signer="governance")
        assert currency.metadata[key] == "new"
    for key in ("total_supply", "operator", "unknown"):
        original = currency.metadata[key]
        with pytest.raises(AssertionError, match="display"):
            currency.change_metadata(key=key, value="bad", signer="governance")
        assert currency.metadata[key] == original


def test_currency_is_recognized_by_the_sdk():
    from xian_py.validator import validate_contract

    valid, errors = validate_contract((CONTRACTS_DIR / "currency.s.py").read_text())
    assert valid, errors


def test_chi_cost_default_rate(client):
    chi_cost = submit_contract(client, "chi_cost", "chi_cost.s.py")
    assert chi_cost.current_value() == 500


def test_chi_cost_update_requires_validators(client):
    chi_cost = submit_contract(
        client,
        "chi_cost",
        "chi_cost.s.py",
        {"initial_rate": 20},
    )

    with pytest.raises(AssertionError, match="Only validators"):
        chi_cost.set_value(new_value=7, signer="alice")

    assert chi_cost.current_value() == 20

    chi_cost.set_value(new_value=7, signer="validators")

    assert chi_cost.current_value() == 7


# The largest chi rate the node prices fees with (vm-core ``valid_chi_rate``):
# a stored rate above it stops every validator at the next paid transaction.
MAX_CHI_RATE = 10**61 - 1


@pytest.mark.parametrize(
    ("rate", "message"), [(0, "greater than 0"), (MAX_CHI_RATE + 1, "Chi cost exceeds")]
)
def test_chi_cost_constructor_rejects_invalid_rate(client, rate, message):
    with pytest.raises(AssertionError, match=message):
        submit_contract(client, "chi_cost", "chi_cost.s.py", {"initial_rate": rate})


def test_chi_cost_refuses_a_rate_the_node_cannot_price_with(client):
    # Genesis refuses such an initial rate itself (xian-abci genesis builder).
    chi_cost = submit_contract(
        client, "chi_cost", "chi_cost.s.py", {"initial_rate": 20}
    )

    with pytest.raises(AssertionError, match="Chi cost exceeds"):
        chi_cost.set_value(new_value=MAX_CHI_RATE + 1, signer="validators")

    with pytest.raises(AssertionError, match="greater than 0"):
        chi_cost.set_value(new_value=0, signer="validators")

    assert chi_cost.current_value() == 20
    chi_cost.set_value(new_value=1, signer="validators")
    assert chi_cost.current_value() == 1
    chi_cost.set_value(new_value=MAX_CHI_RATE, signer="validators")
    assert chi_cost.current_value() == MAX_CHI_RATE


def test_rewards_update_requires_validators(client):
    rewards = submit_contract(client, "rewards", "rewards.s.py")
    new_split = [Decimal("0.65"), 0, 0, Decimal("0.35")]

    with pytest.raises(AssertionError, match="Only validators"):
        rewards.set_value(new_value=new_split, signer="alice")

    assert rewards.current_value() == [Decimal("0.7"), 0, 0, Decimal("0.3")]

    rewards.set_value(new_value=new_split, signer="validators")

    assert rewards.current_value() == new_split


@pytest.mark.parametrize(
    "split, message",
    [
        ([1, 0, 0], "4 values"),
        ([1, False, 0, 0], "numeric"),
        ([1, 0, 0, "0"], "numeric"),
        ([Decimal("0.7"), Decimal("-0.1"), 0, Decimal("0.4")], "non-negative"),
        ([1, 0, 0, Decimal("1e-30")], "sum to 1"),
        ([0, 0, 0, 0], "sum to 1"),
    ],
)
def test_rewards_seed_and_update_reject_invalid_splits(client, split, message):
    with pytest.raises(AssertionError, match=message):
        submit_contract(
            client, "rewards", "rewards.s.py", {"initial_split": split}
        )

    initial = [0, 1, 0, 0]
    rewards = submit_contract(
        client, "rewards", "rewards.s.py", {"initial_split": initial}
    )
    with pytest.raises(AssertionError, match=message):
        rewards.set_value(new_value=split, signer="validators")
    assert rewards.current_value() == initial


def _genesis_owner(name):
    owners = {
        entry["owner"]
        for bundle in CONTRACTS_DIR.glob("contracts_*.json")
        for entry in json.loads(bundle.read_text())["contracts"]
        if entry["name"] == name
    }
    [owner] = owners
    return owner


def _deploy_validators(client, constructor_args=None):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    # Only its owner can call a contract that has one, so deploy it as genesis does.
    submit_contract(client, "dao", "dao.s.py", owner=_genesis_owner("dao"))
    submit_contract(client, "rewards", "rewards.s.py")
    submit_contract(client, "chi_cost", "chi_cost.s.py", {"initial_rate": 20})
    validators = submit_contract(
        client,
        "validators",
        "validators.s.py",
        {
            "genesis_nodes": [NODE1],
            "genesis_registration_fee": 1000,
            **(constructor_args or {}),
        },
    )
    return client.get_contract_proxy("currency"), validators


@pytest.mark.parametrize("rate", [Decimal("7.5"), Decimal(7)])
def test_chi_cost_proposal_rejects_values_the_chi_cost_contract_cannot_store(
    client, rate
):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})

    with pytest.raises(AssertionError, match="Chi cost must be an integer"):
        validators.propose_vote(type_of_vote="chi_cost_change", arg=rate, signer=NODE1)

    assert validators.total_votes.get() == 0
    assert client.get_contract_proxy("chi_cost").current_value() == 20


def test_chi_cost_proposal_rejects_a_rate_the_node_cannot_price_with(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})

    with pytest.raises(AssertionError, match="Chi cost exceeds"):
        validators.propose_vote(
            type_of_vote="chi_cost_change", arg=MAX_CHI_RATE + 1, signer=NODE1
        )

    assert validators.total_votes.get() == 0
    validators.propose_vote(
        type_of_vote="chi_cost_change", arg=MAX_CHI_RATE, signer=NODE1
    )
    assert validators.total_votes.get() == 1


def test_chi_cost_proposal_executes_integer_rates(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})

    validators.propose_vote(type_of_vote="chi_cost_change", arg=7, signer=NODE1)
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert validators.get_vote(proposal_id=1)["status"] == "approved"
    assert client.get_contract_proxy("chi_cost").current_value() == 7


def test_validator_registration_requires_the_signing_account(client):
    currency, validators = _deploy_validators(client)
    client.submit(
        "@export\n"
        "def register():\n"
        "    importlib.import_module('currency').approve(amount=1000, to='validators')\n"
        "    importlib.import_module('validators').register()\n",
        name="con_registrar",
    )
    currency.transfer(amount=1000, to="con_registrar", signer="founder")

    with pytest.raises(AssertionError, match="own account"):
        client.get_contract_proxy("con_registrar").register(signer=CANDIDATE)
    assert not client.raw_driver.get("validators.pending_registrations:con_registrar")
    assert currency.balance_of(address="con_registrar") == 1000

    currency.transfer(amount=1000, to=CANDIDATE, signer="founder")
    currency.approve(amount=1000, to="validators", signer=CANDIDATE)
    validators.register(signer=CANDIDATE)
    assert (
        client.raw_driver.get(f"validators.pending_registrations:{CANDIDATE}") is True
    )


def test_automatic_selection_keeps_announced_validator_until_leave(client):
    _, validators = _deploy_validators(
        client,
        {"genesis_nodes": [NODE1, NODE2], "selection_mode": "auto_top_n"},
    )
    validators.announce_leave(
        signer=NODE1,
        environment={"now": Datetime(2026, 1, 1), "block_num": 1},
    )

    validators.rebalance(
        signer=NODE2,
        environment={"now": Datetime(2026, 1, 2), "block_num": 2},
    )
    assert validators.get_members() == [NODE1, NODE2]
    assert validators.get_validator(account=NODE1)["status"] == "leaving"

    validators.leave(
        signer=NODE1,
        environment={"now": Datetime(2026, 1, 9), "block_num": 3},
    )
    validators.rebalance(
        signer=NODE2,
        environment={"now": Datetime(2026, 1, 9), "block_num": 4},
    )
    assert validators.get_members() == [NODE2]
    assert validators.get_validator(account=NODE1)["status"] == "left"


@pytest.mark.parametrize("required", [0, -1, 3])
def test_vault_seed_requires_attainable_positive_quorum(client, required):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    with pytest.raises(AssertionError, match="Requirement"):
        submit_contract(
            client,
            "team_lock",
            "vault.s.py",
            {"initial_owners": "alice,bob", "initial_required_signatures": required},
        )


def test_vault_cannot_remove_last_owner(client):
    currency = submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice", "initial_required_signatures": 1},
    )
    vault.submit_transaction(to="alice", tx_type="removeOwner", signer="alice")
    with pytest.raises(AssertionError, match="last owner"):
        vault.execute_transaction(tx_id=1, signer="alice")

    assert vault.owner_count.get() == 1
    assert vault.required_signatures.get() == 1
    assert vault.owners["alice"] is True
    assert "change_currency_metadata" not in dir(vault)
    vault.submit_transaction(to="alice", amount=1, signer="alice")
    vault.execute_transaction(tx_id=2, signer="alice")
    assert currency.balance_of(address="alice") == 1


@pytest.mark.parametrize("owners", ["", "alice,alice", "alice, ,bob", "B" * 64])
def test_vault_seed_requires_distinct_valid_owners(client, owners):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    with pytest.raises(AssertionError, match="owner|canonical lowercase"):
        submit_contract(
            client,
            "team_lock",
            "vault.s.py",
            {"initial_owners": owners, "initial_required_signatures": 1},
        )


@pytest.mark.parametrize(
    "stake_amounts,slash_bps",
    [
        (["1e-30", "1e-30", "1e-30", "1e-30"], 5000),
        (["1e-30", "2e-30", "3e-30", "1e-30"], 5000),
        (["1e-30", "1e-30", "2e-30", "3e-30"], 10000),
        (["1e-30", "1e-30", "1e-30", "1e-30"], 1),
        (["100", "900", "125", "0.5"], 500),
        (["100", "1e-30", "2e-30", "1"], 3333),
    ],
    ids=["tiny", "uneven", "full-slash", "rounded-zero", "normal", "mixed"],
)
def test_slashing_keeps_nonnegative_balances_and_conserves_value(
    client, stake_amounts, slash_bps
):
    currency, validators = _deploy_validators(client)
    amounts = [Decimal(amount) for amount in stake_amounts]
    for account, amount in zip([NODE1, "alice", "bob", "carol"], amounts):
        currency.transfer(amount=amount, to=account, signer="founder")
        currency.approve(amount=amount, to="validators", signer=account)
        if account == NODE1:
            validators.bond_self(amount=amount, signer=account)
        else:
            validators.delegate(validator=NODE1, amount=amount, signer=account)

    proposal = validators.propose_vote(
        type_of_vote="slash_member",
        arg={"member": NODE1, "slash_bps": slash_bps},
        signer=NODE1,
    )
    assert proposal["status"] == "approved"
    record = validators.get_validator(account=NODE1)
    values = [
        validators.get_delegation(delegator=delegator, validator=NODE1)["amount"]
        for delegator in ["alice", "bob", "carol"]
    ]
    remaining = [record["self_bond"], *values]
    assert all(amount >= 0 for amount in remaining)
    assert all(after <= before for before, after in zip(amounts, remaining))
    with localcontext() as context:
        context.prec = 100
        expected_slash = (sum(amounts) * slash_bps / 10000).quantize(
            Decimal("1e-30"), rounding=ROUND_DOWN
        )
        assert proposal["result"]["slash_amount"] == expected_slash
        # The stake is conserved per pool; a holder's value is its share of
        # the pool, rounded down (at most one unit per holder stays pooled).
        assert (
            record["self_bond"] + record["total_delegated"]
            == sum(amounts) - expected_slash
        )
        assert 0 <= record["total_delegated"] - sum(values) < Decimal("3e-30")
    assert currency.balance_of(address="validators") == record["total_bond"]


def test_governance_executes_currency_metadata_proposal(client):
    currency, _ = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    governance = submit_contract(
        client, "governance", "governance.s.py", {"membership_contract_name": "validators"}
    )
    governance.propose_contract_call(
        target_contract="currency",
        target_function="change_metadata",
        kwargs={"key": "token_name", "value": "Approved"},
        signer=NODE1,
    )
    assert currency.metadata["token_name"] == "XIAN"
    governance.vote(proposal_id=1, support=True, signer=NODE2)
    assert currency.metadata["token_name"] == "Approved"


def test_governance_rejects_non_boolean_emergency_and_vote_values(client):
    _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    governance = submit_contract(
        client,
        "governance",
        "governance.s.py",
        {"membership_contract_name": "validators"},
    )
    environment = {"now": Datetime(2026, 1, 1), "block_num": 10}
    patch = {
        "patch_id": "reviewed-patch",
        "bundle_hash": "a" * 64,
        "activation_height": 30,
        "signer": NODE1,
        "environment": environment,
    }
    with pytest.raises(AssertionError, match="emergency must be a boolean"):
        governance.propose_state_patch(emergency="false", **patch)

    proposal = governance.propose_state_patch(**patch)
    assert proposal["yes_votes"] == 1
    vote = {"proposal_id": 1, "signer": NODE2, "environment": environment}
    with pytest.raises(AssertionError, match="support must be a boolean"):
        governance.vote(support="false", **vote)

    proposal = governance.vote(support=False, **vote)
    assert proposal["yes_votes"] == 1
    assert proposal["no_votes"] == 1
    assert proposal["status"] == "rejected"


def test_state_patch_votes_reject_passed_activation_height(client):
    _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    governance = submit_contract(
        client,
        "governance",
        "governance.s.py",
        {
            "membership_contract_name": "validators",
            "approval_threshold_numerator": 1,
            "approval_threshold_denominator": 1,
            "min_patch_delay_blocks": 2,
        },
    )
    governance.propose_state_patch(
        patch_id="late-patch",
        bundle_hash="a" * 64,
        activation_height=12,
        signer=NODE1,
        environment={"now": Datetime(2026, 1, 1), "block_num": 10},
    )
    with pytest.raises(AssertionError, match="activation height"):
        governance.vote(
            proposal_id=1,
            support=True,
            signer=NODE2,
            environment={"now": Datetime(2026, 1, 1), "block_num": 13},
        )

    proposal = governance.get_proposal(proposal_id=1)
    assert proposal["status"] == "pending"
    assert proposal["yes_votes"] == 1
    assert governance.get_patch(patch_id="late-patch")["status"] == "proposed"
    assert client.raw_driver.get("governance.scheduled_patches:12:late-patch") is None


@pytest.mark.parametrize("vote_height", [11, 12])
def test_state_patch_can_be_approved_through_activation_height(client, vote_height):
    _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    governance = submit_contract(
        client,
        "governance",
        "governance.s.py",
        {
            "membership_contract_name": "validators",
            "approval_threshold_numerator": 1,
            "approval_threshold_denominator": 1,
            "min_patch_delay_blocks": 2,
        },
    )
    governance.propose_state_patch(
        patch_id="on-time-patch",
        bundle_hash="a" * 64,
        activation_height=12,
        signer=NODE1,
        environment={"now": Datetime(2026, 1, 1), "block_num": 10},
    )
    proposal = governance.vote(
        proposal_id=1,
        support=True,
        signer=NODE2,
        environment={"now": Datetime(2026, 1, 1), "block_num": vote_height},
    )
    assert proposal["status"] == "approved"
    assert governance.get_patch(patch_id="on-time-patch")["status"] == "approved"
    assert (
        client.raw_driver.get("governance.scheduled_patches:12:on-time-patch") is True
    )


def test_vault_counts_only_current_owners_toward_transaction_quorum(client):
    currency = submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice,bob,carol", "initial_required_signatures": 2},
    )
    vault.submit_transaction(to="recipient", amount=100, signer="alice")
    vault.approve_transaction(tx_id=1, signer="bob")
    vault.submit_transaction(to="bob", tx_type="removeOwner", signer="alice")
    vault.approve_transaction(tx_id=2, signer="carol")
    vault.execute_transaction(tx_id=2, signer="alice")

    with pytest.raises(AssertionError, match="Not enough approvals"):
        vault.execute_transaction(tx_id=1, signer="alice")
    assert currency.balance_of(address="recipient") == 0
    assert vault.transactions[1, "executed"] is False

    vault.approve_transaction(tx_id=1, signer="carol")
    vault.execute_transaction(tx_id=1, signer="alice")
    assert currency.balance_of(address="recipient") == 100


def test_vault_approvals_and_execution_are_single_use(client):
    currency = submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice,bob", "initial_required_signatures": 2},
    )
    vault.submit_transaction(to="recipient", amount=100, signer="alice")
    vault.approve_transaction(tx_id=1, signer="bob")
    assert vault.transactions[1, "approvals"] == 2
    assert vault.transactions[1, "approvers", "alice"] is True
    assert vault.transactions[1, "approvers", "bob"] is True
    with pytest.raises(AssertionError, match="Already approved"):
        vault.approve_transaction(tx_id=1, signer="bob")
    vault.execute_transaction(tx_id=1, signer="alice")
    assert vault.transactions[1, "executed"] is True
    with pytest.raises(AssertionError, match="already executed"):
        vault.execute_transaction(tx_id=1, signer="alice")
    assert currency.balance_of(address="recipient") == 100


def test_vault_owner_changes_keep_count_and_quorum_consistent(client):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice,bob", "initial_required_signatures": 2},
    )
    vault.submit_transaction(to="carol", tx_type="addOwner", signer="alice")
    vault.approve_transaction(tx_id=1, signer="bob")
    vault.execute_transaction(tx_id=1, signer="alice")
    assert vault.owners["carol"] is not True
    with pytest.raises(AssertionError, match="invitee"):
        vault.accept_ownership(signer="bob")
    vault.accept_ownership(signer="carol")
    assert vault.owners["carol"] is True
    assert vault.owner_count.get() == 3
    vault.submit_transaction(to="carol", tx_type="addOwner", signer="alice")
    vault.approve_transaction(tx_id=2, signer="bob")
    with pytest.raises(AssertionError, match="already an owner"):
        vault.execute_transaction(tx_id=2, signer="alice")

    vault.submit_transaction(to="bob", tx_type="removeOwner", signer="alice")
    vault.approve_transaction(tx_id=3, signer="carol")
    vault.execute_transaction(tx_id=3, signer="alice")
    assert vault.owner_count.get() == 2
    vault.submit_transaction(to="carol", tx_type="removeOwner", signer="alice")
    vault.approve_transaction(tx_id=4, signer="carol")
    vault.execute_transaction(tx_id=4, signer="alice")
    assert vault.owner_count.get() == 1
    assert vault.required_signatures.get() == 1
    with pytest.raises(AssertionError, match="Only owners"):
        vault.submit_transaction(to="bob", amount=1, signer="carol")


def test_vault_quorum_can_revoke_an_unaccepted_invitation(client):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice", "initial_required_signatures": 1},
    )
    vault.submit_transaction(to="bob", tx_type="addOwner", signer="alice")
    vault.execute_transaction(tx_id=1, signer="alice")
    vault.submit_transaction(to="bob", tx_type="removeOwner", signer="alice")
    vault.execute_transaction(tx_id=2, signer="alice")
    with pytest.raises(AssertionError, match="invitee"):
        vault.accept_ownership(signer="bob")
    assert vault.owner_count.get() == 1
    assert vault.required_signatures.get() == 1


@pytest.mark.parametrize(
    "requirement,allowed",
    [(0, False), (1, True), (2, True), (3, False), (Decimal("1.9"), False)],
)
def test_vault_quorum_changes_require_positive_attainable_value(
    client, requirement, allowed
):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice,bob", "initial_required_signatures": 2},
    )
    vault.submit_transaction(
        amount=requirement, tx_type="changeRequirement", signer="alice"
    )
    vault.approve_transaction(tx_id=1, signer="bob")
    if allowed:
        vault.execute_transaction(tx_id=1, signer="alice")
        assert vault.required_signatures.get() == requirement
    else:
        with pytest.raises(AssertionError, match="Requirement"):
            vault.execute_transaction(tx_id=1, signer="alice")
        assert vault.required_signatures.get() == 2


@pytest.mark.parametrize("new_owner", ["", " ", "\t", "B" * 64])
def test_vault_cannot_add_invalid_owner(client, new_owner):
    submit_contract(client, "currency", "currency.s.py", CURRENCY_ARGS)
    vault = submit_contract(
        client,
        "team_lock",
        "vault.s.py",
        {"initial_owners": "alice", "initial_required_signatures": 1},
    )
    vault.submit_transaction(to=new_owner, tx_type="addOwner", signer="alice")
    with pytest.raises(AssertionError, match="owner|canonical lowercase"):
        vault.execute_transaction(tx_id=1, signer="alice")
    assert vault.owner_count.get() == 1
    assert vault.required_signatures.get() == 1


def _fund_candidate(client, account=CANDIDATE, amount=5000):
    currency = client.get_contract_proxy("currency")
    currency.transfer(amount=amount, to=account, signer="founder")
    currency.approve(amount=amount, to="validators", signer=account)


def _validator_power(client, account):
    return client.raw_driver.get(f"validators.powers:{account}")


@pytest.mark.parametrize(
    "account", [CANDIDATE.upper(), "D4" + "d4" * 31, "alice", "d4" * 31]
)
def test_registration_requires_a_canonical_lowercase_key(client, account):
    _deploy_validators(client)
    _fund_candidate(client, account.lower())
    validators = client.get_contract_proxy("validators")

    with pytest.raises(AssertionError, match="canonical"):
        validators.register(signer=account)

    assert not client.raw_driver.get(f"validators.pending_registrations:{account}")


@pytest.mark.parametrize("reward_key", [None, "", NODE1])
def test_registration_validates_reward_recipient_and_stakes_the_fee(client, reward_key):
    currency, validators = _deploy_validators(client)
    _fund_candidate(client)
    balance = currency.balance_of(address=CANDIDATE)

    with pytest.raises(AssertionError, match="reserved storage separator"):
        validators.register(reward_key="invalid:key", signer=CANDIDATE)
    assert currency.balance_of(address=CANDIDATE) == balance

    record = validators.register(reward_key=reward_key, signer=CANDIDATE)
    recipient = reward_key or CANDIDATE
    assert record["reward_key"] == recipient
    assert record["self_bond"] == record["total_bond"] == 1000
    assert currency.balance_of(address=CANDIDATE) == balance - 1000
    # The stake goes back to its owner, not to the account that gets the rewards.
    validators.unregister(signer=CANDIDATE)
    [unbond] = validators.get_pending_unbond_ids(owner=CANDIDATE)
    assert validators.get_pending_unbond(unbond_id=unbond)["amount"] == 1000


def test_case_variant_cannot_take_a_second_validator_seat(client):
    _, validators = _deploy_validators(
        client,
        {"genesis_nodes": [NODE1, NODE2], "selection_mode": "auto_top_n"},
    )
    _fund_candidate(client, NODE1)

    with pytest.raises(AssertionError, match="canonical"):
        validators.register(signer=NODE1.upper(), environment={"block_num": 1})
    validators.rebalance(signer=NODE1, environment={"block_num": 2})

    assert validators.get_members() == [NODE1, NODE2]


@pytest.mark.parametrize("genesis_nodes", [[NODE1.upper()], ["node1"], [NODE1, ""]])
def test_seed_requires_canonical_genesis_validator_keys(client, genesis_nodes):
    with pytest.raises(AssertionError, match="canonical"):
        _deploy_validators(client, {"genesis_nodes": genesis_nodes})


def test_add_member_activates_with_the_power_fixed_at_proposal(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2, NODE3]})
    _fund_candidate(client)
    validators.register(requested_validator_power=10, signer=CANDIDATE)
    proposal = validators.propose_vote(
        type_of_vote="add_member", arg=CANDIDATE, signer=NODE1
    )
    assert proposal["member_power"] == 10
    assert proposal["required_yes_weight"] == 24
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    validators.update_registration(requested_validator_power=1000, signer=CANDIDATE)
    validators.vote(proposal_id=1, vote="yes", signer=NODE3)

    assert CANDIDATE in validators.get_members()
    assert _validator_power(client, CANDIDATE) == 10


@pytest.mark.parametrize(
    "power,allowed",
    [
        (1, True),
        (MAX_VALIDATOR_POWER, True),
        (0, False),
        (MAX_VALIDATOR_POWER + 1, False),
        (2**70, False),
    ],
)
def test_requested_validator_power_is_capped(client, power, allowed):
    _, validators = _deploy_validators(client)
    _fund_candidate(client)
    if allowed:
        validators.register(requested_validator_power=power, signer=CANDIDATE)
        validators.update_registration(
            requested_validator_power=power, signer=CANDIDATE
        )
        assert validators.get_validator(account=CANDIDATE)["requested_power"] == power
        return

    with pytest.raises(AssertionError, match="Validator power"):
        validators.register(requested_validator_power=power, signer=CANDIDATE)
    validators.register(signer=CANDIDATE)
    with pytest.raises(AssertionError, match="Validator power"):
        validators.update_registration(
            requested_validator_power=power, signer=CANDIDATE
        )
    assert validators.get_validator(account=CANDIDATE)["requested_power"] == 10


def test_governance_cannot_set_power_above_the_cap(client):
    _, validators = _deploy_validators(client, {"power_mode": "requested"})

    with pytest.raises(AssertionError, match="Validator power"):
        validators.propose_vote(
            type_of_vote="set_member_power",
            arg={"member": NODE1, "power": MAX_VALIDATOR_POWER + 1},
            signer=NODE1,
        )
    validators.propose_vote(
        type_of_vote="set_member_power",
        arg={"member": NODE1, "power": MAX_VALIDATOR_POWER},
        signer=NODE1,
    )
    assert _validator_power(client, NODE1) == MAX_VALIDATOR_POWER


@pytest.mark.parametrize("power,allowed", [(5, True), (6, False)])
def test_power_changes_keep_total_within_consensus_limit(client, power, allowed):
    _, validators = _deploy_validators(
        client, {"power_mode": "requested", "genesis_nodes": [NODE1, NODE2]}
    )
    client.raw_driver.set(f"validators.powers:{NODE2}", MAX_TOTAL_VOTING_POWER - 5)
    arg = {"member": NODE1, "power": power}
    validators.propose_vote(type_of_vote="set_member_power", arg=arg, signer=NODE1)

    if allowed:
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)
        assert _validator_power(client, NODE1) == power
        return
    with pytest.raises(AssertionError, match="consensus maximum"):
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    assert _validator_power(client, NODE1) == 10


def test_genesis_power_is_capped(client):
    with pytest.raises(AssertionError, match="Validator power"):
        _deploy_validators(client, {"genesis_powers": {NODE1: MAX_VALIDATOR_POWER + 1}})


def test_stake_weighted_power_is_capped(client):
    submit_contract(
        client,
        "currency",
        "currency.s.py",
        {"initial_balances": {NODE1: MAX_VALIDATOR_POWER * 2}},
    )
    submit_contract(client, "dao", "dao.s.py")
    submit_contract(client, "rewards", "rewards.s.py")
    submit_contract(client, "chi_cost", "chi_cost.s.py", {"initial_rate": 20})
    validators = submit_contract(
        client,
        "validators",
        "validators.s.py",
        {
            "genesis_nodes": [NODE1],
            "genesis_registration_fee": 1000,
            "selection_mode": "auto_top_n",
            "power_mode": "stake_weighted",
        },
    )
    client.get_contract_proxy("currency").approve(
        amount=MAX_VALIDATOR_POWER * 2, to="validators", signer=NODE1
    )
    validators.bond_self(amount=MAX_VALIDATOR_POWER * 2, signer=NODE1)
    validators.rebalance(signer=NODE1, environment={"block_num": 1})

    assert _validator_power(client, NODE1) == MAX_VALIDATOR_POWER


def test_last_active_validator_cannot_leave(client):
    _, validators = _deploy_validators(client)
    validators.announce_leave(signer=NODE1, environment={"now": Datetime(2026, 1, 1)})

    with pytest.raises(AssertionError, match="last active validator"):
        validators.leave(signer=NODE1, environment={"now": Datetime(2026, 1, 9)})

    assert validators.get_members() == [NODE1]


@pytest.mark.parametrize(
    "type_of_vote,arg",
    [("remove_member", NODE1), ("jail_member", {"member": NODE1})],
)
def test_governance_cannot_remove_or_jail_the_last_active_validator(
    client, type_of_vote, arg
):
    _, validators = _deploy_validators(client)

    with pytest.raises(AssertionError, match="last active validator"):
        validators.propose_vote(type_of_vote=type_of_vote, arg=arg, signer=NODE1)

    assert validators.get_members() == [NODE1]
    assert validators.get_validator(account=NODE1)["jailed"] is False


def test_evidence_slashes_but_does_not_jail_the_last_active_validator(client):
    currency, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    currency.transfer(amount=100, to=NODE2, signer="founder")
    currency.approve(amount=100, to="validators", signer=NODE2)
    validators.bond_self(amount=100, signer=NODE2)

    for evidence_id, member in enumerate([NODE1, NODE2]):
        result = validators.apply_evidence_penalty(
            member=member,
            infraction_type="DUPLICATE_VOTE",
            evidence_id=f"ev-{evidence_id}",
            evidence_height=5,
            signer="__evidence_penalty_driver__",
        )

    assert result["jailed_now"] is False
    assert result["slash_result"]["slash_amount"] == 5
    assert validators.get_members() == [NODE2]
    assert validators.get_validator(account=NODE2)["jailed"] is False


def test_policy_update_cannot_select_an_empty_validator_set(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    validators.propose_vote(
        type_of_vote="update_policy",
        arg={"selection_mode": "auto_top_n", "min_self_bond": 1},
        signer=NODE1,
    )

    with pytest.raises(AssertionError, match="no active validators"):
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert validators.get_members() == [NODE1, NODE2]
    assert validators.get_policy_config()["selection_mode"] == "manual"


def test_epoch_rebalance_retains_the_set_when_nobody_is_eligible(client):
    _, validators = _deploy_validators(
        client,
        {
            "genesis_nodes": [NODE1, NODE2],
            "selection_mode": "auto_top_n",
            "min_self_bond": 1,
        },
    )

    result = validators.rebalance(signer=NODE1, environment={"block_num": 1})

    assert result["retained"] is True
    assert validators.get_members() == [NODE1, NODE2]
    with pytest.raises(AssertionError, match="Already rebalanced"):
        validators.rebalance(signer=NODE1, environment={"block_num": 1})


@pytest.mark.parametrize("no_weight", [2, 3])
def test_vote_rejects_only_when_remaining_weight_cannot_pass(client, no_weight):
    # Nine of eleven units are required. A no vote with weight two
    # still allows approval, while weight three makes it impossible.
    _, validators = _deploy_validators(
        client,
        {
            "genesis_nodes": [NODE1, NODE2, NODE3],
            "genesis_powers": {NODE1: 3, NODE2: no_weight, NODE3: 8 - no_weight},
            "power_mode": "requested",
        },
    )
    proposal = validators.propose_vote(
        type_of_vote="topic_vote", arg={"topic": "x"}, signer=NODE1
    )
    assert proposal["required_yes_weight"] == 9

    result = validators.vote(proposal_id=1, vote="no", signer=NODE2)
    assert result == validators.get_vote(proposal_id=1)
    assert result["no_weight"] == no_weight
    if no_weight == 2:
        assert result["status"] == "pending"
        result = validators.vote(proposal_id=1, vote="yes", signer=NODE3)
        assert result["yes_weight"] == 9
        assert result["status"] == "approved"
    else:
        assert result["status"] == "rejected"
    assert result["finalized"] is True


def test_vote_returns_the_finalized_proposal_record(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    validators.propose_vote(type_of_vote="topic_vote", arg={"topic": "x"}, signer=NODE1)

    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert result["status"] == "approved"
    assert result["finalized"] is True


def test_validator_vote_cost_does_not_grow_with_earlier_votes(client):
    nodes = [f"{index:02x}" * 32 for index in range(1, 14)]
    _, validators = _deploy_validators(
        client, {"genesis_nodes": nodes, "max_validators": len(nodes)}
    )
    proposal = validators.propose_vote(
        type_of_vote="topic_vote", arg={"topic": "x"}, signer=nodes[0]
    )
    assert proposal["proposer"] == nodes[0]

    # Eleven of thirteen approve: these nine votes stay below the threshold.
    votes = [
        validators.vote(
            proposal_id=1,
            vote="yes",
            signer=node,
            metering=True,
            chi=200_000,
            return_full_output=True,
        )
        for node in nodes[1:10]
    ]

    assert [vote["status_code"] for vote in votes] == [0] * 9
    # Raw cost, in thousandths of a chi: whole chi would hide growth or, next to
    # a rounding boundary, show some that is not there.
    costs = [vote["contract_costs"]["validators"] for vote in votes]
    assert len(set(costs[:-1])) == 1
    # The last vote stores a count of 10, one digit more than the others.
    assert 0 <= costs[-1] - costs[0] < 1_000
    record = validators.get_vote(proposal_id=1)
    assert (record["status"], record["yes"]) == ("pending", 10)


@pytest.mark.parametrize("voter", [NODE1, NODE2])
@pytest.mark.parametrize("choice", ["yes", "no"])
def test_validator_can_vote_only_once_on_a_proposal(client, voter, choice):
    _, validators = _deploy_validators(
        client, {"genesis_nodes": [NODE1, NODE2, NODE3, "d5" * 32, "e6" * 32]}
    )
    # Proposing is the proposer's vote.
    validators.propose_vote(type_of_vote="topic_vote", arg={"topic": "x"}, signer=NODE1)
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    before = validators.get_vote(proposal_id=1)

    with pytest.raises(AssertionError, match="Already voted"):
        validators.vote(proposal_id=1, vote=choice, signer=voter)

    assert validators.get_vote(proposal_id=1) == before


def test_add_member_proposal_is_rejected_when_candidate_was_jailed(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    _fund_candidate(client)
    validators.register(signer=CANDIDATE)
    validators.propose_vote(type_of_vote="add_member", arg=CANDIDATE, signer=NODE1)
    validators.propose_vote(
        type_of_vote="jail_member", arg={"member": CANDIDATE}, signer=NODE1
    )
    validators.vote(proposal_id=2, vote="yes", signer=NODE2)

    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert result["status"] == "rejected"
    assert result["finalized"] is True
    assert CANDIDATE not in validators.get_members()


def test_remove_member_proposal_is_rejected_when_member_was_already_removed(client):
    currency, validators = _deploy_validators(
        client, {"genesis_nodes": [NODE1, NODE2, NODE3]}
    )
    validators.propose_vote(type_of_vote="remove_member", arg=NODE3, signer=NODE1)
    validators.propose_vote(type_of_vote="remove_member", arg=NODE3, signer=NODE1)
    for voter in [NODE2, NODE3]:
        validators.vote(proposal_id=1, vote="yes", signer=voter)
    validators.vote(proposal_id=2, vote="yes", signer=NODE2)
    balance_before = currency.balance_of(address="validators")

    result = validators.vote(proposal_id=2, vote="yes", signer=NODE3)

    assert result["status"] == "rejected"
    assert validators.get_vote(proposal_id=1)["status"] == "approved"
    assert validators.get_members() == [NODE1, NODE2]
    assert currency.balance_of(address="validators") == balance_before


def test_jail_member_proposal_is_rejected_when_member_is_already_jailed(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2, NODE3]})
    validators.propose_vote(
        type_of_vote="jail_member", arg={"member": NODE3}, signer=NODE1
    )
    validators.apply_evidence_penalty(
        member=NODE3,
        infraction_type="DUPLICATE_VOTE",
        evidence_id="ev-1",
        signer="__evidence_penalty_driver__",
    )

    validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    result = validators.vote(proposal_id=1, vote="yes", signer=NODE3)

    assert result["status"] == "rejected"
    assert validators.get_validator(account=NODE3)["jailed"] is True


def test_token_factory_defaults_controllers_to_the_calling_contract(client):
    token_factory = submit_contract(client, "token_factory", "token_factory.s.py")
    client.submit(
        "@export\n"
        "def launch():\n"
        "    return importlib.import_module('token_factory').create_token(\n"
        "        token_contract='con_launched', token_name='L', token_symbol='L',\n"
        "        initial_supply=100)\n",
        name="con_launchpad",
    )

    result = client.get_contract_proxy("con_launchpad").launch(signer="relayer")
    assert result == {
        "contract": "con_launched",
        "creator": "relayer",
        "initial_holder": "con_launchpad",
        "operator": "con_launchpad",
    }
    assert client.raw_driver.get("con_launched.__developer__") == "con_launchpad"

    token = client.get_contract_proxy("con_launched")
    assert token.balance_of(address="con_launchpad") == 100
    assert token.balance_of(address="relayer") == 0
    assert client.get_var("con_launched", "operator") == "con_launchpad"
    assert token_factory is not None


def test_seed_requires_at_least_one_genesis_validator(client):
    with pytest.raises(AssertionError, match="at least one validator"):
        _deploy_validators(client, {"genesis_nodes": []})


def test_evidence_rebalance_retains_the_set_when_nobody_remains_eligible(client):
    currency, validators = _deploy_validators(
        client, {"selection_mode": "auto_top_n", "min_self_bond": 1}
    )
    currency.transfer(amount=1, to=NODE1, signer="founder")
    currency.approve(amount=1, to="validators", signer=NODE1)
    validators.bond_self(amount=1, signer=NODE1)

    result = validators.apply_evidence_penalty(
        member=NODE1,
        infraction_type="DUPLICATE_VOTE",
        evidence_id="ev-1",
        evidence_height=0,
        signer="__evidence_penalty_driver__",
        environment={"block_num": 1},
    )

    assert result["slash_result"]["slash_amount"] == Decimal("0.05")
    assert validators.get_members() == [NODE1]


def test_second_hybrid_add_member_proposal_is_rejected_after_approval(client):
    _, validators = _deploy_validators(
        client,
        {
            "genesis_nodes": [NODE1, NODE2],
            "selection_mode": "hybrid",
            "max_validators": 2,
        },
    )
    _fund_candidate(client)
    validators.register(signer=CANDIDATE)
    for _ in range(2):
        validators.propose_vote(type_of_vote="add_member", arg=CANDIDATE, signer=NODE1)
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    result = validators.vote(proposal_id=2, vote="yes", signer=NODE2)

    assert validators.get_vote(proposal_id=1)["status"] == "approved"
    assert validators.get_validator(account=CANDIDATE)["status"] == "approved"
    assert result["status"] == "rejected"


def test_hybrid_approval_keeps_the_power_fixed_at_proposal(client):
    _, validators = _deploy_validators(
        client,
        {
            "genesis_nodes": [NODE1, NODE2],
            "selection_mode": "hybrid",
            "power_mode": "requested",
            "max_new_power_bps": 10000,
        },
    )
    _fund_candidate(client)
    validators.register(requested_validator_power=10, signer=CANDIDATE)
    validators.propose_vote(type_of_vote="add_member", arg=CANDIDATE, signer=NODE1)
    validators.update_registration(requested_validator_power=1000, signer=CANDIDATE)

    validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert CANDIDATE in validators.get_members()
    assert _validator_power(client, CANDIDATE) == 10


@pytest.mark.parametrize(
    "type_of_vote,arg",
    [("remove_member", NODE2), ("jail_member", {"member": NODE2})],
)
def test_open_proposal_is_rejected_when_target_became_last_active_validator(
    client, type_of_vote, arg
):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    validators.propose_vote(type_of_vote=type_of_vote, arg=arg, signer=NODE1)
    validators.apply_evidence_penalty(
        member=NODE1,
        infraction_type="DUPLICATE_VOTE",
        evidence_id="ev-1",
        signer="__evidence_penalty_driver__",
    )

    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert result["status"] == "rejected"
    assert validators.get_members() == [NODE2]
    assert validators.get_validator(account=NODE2)["jailed"] is False


def _bond(client, validators, account, amount):
    currency = client.get_contract_proxy("currency")
    currency.transfer(amount=amount, to=account, signer="founder")
    currency.approve(amount=amount, to="validators", signer=account)
    validators.bond_self(amount=amount, signer=account)


def test_epoch_rebalance_reports_a_changed_set_as_not_retained(client):
    _, validators = _deploy_validators(
        client,
        {
            "selection_mode": "auto_top_n",
            "min_self_bond": 1,
            "max_new_power_bps": 10000,
        },
    )
    _bond(client, validators, NODE1, 10)
    _fund_candidate(client)
    validators.register(signer=CANDIDATE)
    validators.bond_self(amount=10, signer=CANDIDATE)

    result = validators.rebalance(signer=NODE1, environment={"block_num": 1})

    assert result["retained"] is False
    assert result["activated"] == [CANDIDATE]
    assert sorted(validators.get_members()) == sorted([NODE1, CANDIDATE])


def test_jailing_evidence_rebalances_an_automatic_set(client):
    _, validators = _deploy_validators(
        client,
        {
            "genesis_nodes": [NODE1, NODE2],
            "selection_mode": "auto_top_n",
            "min_self_bond": 1,
            "max_validators": 2,
            "max_new_power_bps": 10000,
        },
    )
    _bond(client, validators, NODE2, 10)
    _fund_candidate(client)
    validators.register(signer=CANDIDATE)
    validators.bond_self(amount=10, signer=CANDIDATE)

    result = validators.apply_evidence_penalty(
        member=NODE1,
        infraction_type="DUPLICATE_VOTE",
        evidence_id="ev-1",
        signer="__evidence_penalty_driver__",
    )

    assert result["applied"] is True
    assert result["jailed_now"] is True
    assert result["slash_result"] is None
    assert sorted(validators.get_members()) == sorted([NODE2, CANDIDATE])


def test_add_member_is_rejected_after_the_candidate_unregisters(client):
    _, validators = _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2, NODE3]})
    _fund_candidate(client)
    validators.register(signer=CANDIDATE)
    validators.propose_vote(type_of_vote="add_member", arg=CANDIDATE, signer=NODE1)
    validators.unregister(signer=CANDIDATE)

    validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    result = validators.vote(proposal_id=1, vote="yes", signer=NODE3)

    assert result["status"] == "rejected"
    assert CANDIDATE not in validators.get_members()


def test_jailing_evidence_rebalances_even_after_this_epochs_rebalance(client):
    _, validators = _deploy_validators(
        client,
        {
            "genesis_nodes": [NODE1, NODE2],
            "selection_mode": "auto_top_n",
            "min_self_bond": 1,
        },
    )
    _bond(client, validators, NODE1, 10)
    _bond(client, validators, NODE2, 10)
    validators.rebalance(signer=NODE1, environment={"block_num": 1})

    result = validators.apply_evidence_penalty(
        member=NODE1,
        infraction_type="DUPLICATE_VOTE",
        evidence_id="ev-1",
        signer="__evidence_penalty_driver__",
        environment={"block_num": 1},
    )

    assert result["jailed_now"] is True
    assert validators.get_members() == [NODE2]


@pytest.mark.parametrize(
    ("patch_id", "bundle_hash", "field"),
    [
        ("ab", "a" * 64, "patch_id"),
        ("a" * 129, "a" * 64, "patch_id"),
        ("_abc", "a" * 64, "patch_id"),
        ("badID", "a" * 64, "patch_id"),
        ("bad.id", "a" * 64, "patch_id"),
        ("aéz", "a" * 64, "patch_id"),
        (["a", "b", "c"], "a" * 64, "patch_id must be text"),
        ("abc", "abc123", "bundle_hash"),
        ("abc", "A" * 64, "bundle_hash"),
        ("abc", "g" * 64, "bundle_hash"),
        ("abc", "0" * 32 + " " + "f" * 31, "bundle_hash"),
        ("abc", ["a"] * 64, "bundle_hash must be text"),
    ],
)
def test_governance_refuses_patches_no_node_bundle_can_match(
    client, patch_id, bundle_hash, field
):
    # Keep approval pending so event validation at scheduling cannot mask a bad proposal.
    _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    governance = submit_contract(
        client, "governance", "governance.s.py", {"membership_contract_name": "validators"}
    )
    kwargs = {
        "activation_height": 30,
        "signer": NODE1,
        "environment": {"now": Datetime(2026, 1, 1), "block_num": 10},
    }
    with pytest.raises(AssertionError, match=field):
        governance.propose_state_patch(patch_id=patch_id, bundle_hash=bundle_hash, **kwargs)
    assert governance.proposal_count.get() == 0
    assert client.raw_driver.get("governance.proposals:1:kind") is None


@pytest.mark.parametrize("patch_id", ["0_-", "a" * 128])
def test_governance_schedules_valid_patch_identifier_boundaries(client, patch_id):
    _deploy_validators(client, {"genesis_nodes": [NODE1]})
    governance = submit_contract(
        client, "governance", "governance.s.py", {"membership_contract_name": "validators"}
    )
    proposal = governance.propose_state_patch(
        patch_id=patch_id,
        bundle_hash="0123456789abcdef" * 4,
        activation_height=30,
        signer=NODE1,
        environment={"now": Datetime(2026, 1, 1), "block_num": 10},
    )
    assert proposal["status"] == "approved"
    assert client.raw_driver.get(f"governance.scheduled_patches:30:{patch_id}") is True


@pytest.mark.parametrize(
    ("type_of_vote", "arg"),
    [("remove_member", NODE2), ("jail_member", {"member": NODE2})],
)
def test_power_vote_cannot_restore_an_inactive_members_power(client, type_of_vote, arg):
    _, validators = _deploy_validators(
        client, {"power_mode": "requested", "genesis_nodes": [NODE1, NODE2]}
    )
    validators.propose_vote(
        type_of_vote="set_member_power", arg={"member": NODE2, "power": 15}, signer=NODE1
    )
    validators.propose_vote(type_of_vote=type_of_vote, arg=arg, signer=NODE1)
    validators.vote(proposal_id=2, vote="yes", signer=NODE2)
    assert validators.get_members() == [NODE1]

    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert _validator_power(client, NODE2) == 0
    assert validators.get_validator(account=NODE2)["requested_power"] == 10
    assert result["status"] == "rejected"


@pytest.mark.parametrize(
    "vote_type,arg",
    [
        ("remove_member", NODE2),
        ("jail_member", {"member": NODE2}),
        ("set_member_power", {"member": NODE2, "power": 50}),
        ("unjail_member", CANDIDATE),
        ("add_member", CANDIDATE),
    ],
)
def test_open_membership_votes_obey_current_selection_policy(client, vote_type, arg):
    _, validators = _deploy_validators(
        client, {"power_mode": "requested", "genesis_nodes": [NODE1, NODE2]}
    )
    _fund_candidate(client)
    validators.register(signer=CANDIDATE)
    if vote_type == "unjail_member":
        validators.propose_vote(
            type_of_vote="jail_member", arg={"member": CANDIDATE}, signer=NODE1
        )
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    validators.propose_vote(type_of_vote=vote_type, arg=arg, signer=NODE1)
    pending_id = validators.total_votes.get()
    validators.propose_vote(
        type_of_vote="update_policy",
        arg={
            "selection_mode": "auto_top_n",
            "power_mode": "requested",
            "manual_override_enabled": False,
            "max_active_set_churn": 0,
        },
        signer=NODE1,
    )
    validators.vote(proposal_id=pending_id + 1, vote="yes", signer=NODE2)
    result = validators.vote(proposal_id=pending_id, vote="yes", signer=NODE2)

    assert result["status"] == "rejected"
    assert validators.get_members() == [NODE1, NODE2]
    assert _validator_power(client, NODE2) == 10
    assert validators.get_validator(account=CANDIDATE)["status"] == "pending"
    assert validators.get_validator(account=CANDIDATE)["jailed"] == (vote_type == "unjail_member")


@pytest.mark.parametrize("status", ["rejected", "expired"])
def test_unscheduled_patch_tracks_terminal_proposal(client, status):
    _deploy_validators(client, {"genesis_nodes": [NODE1, NODE2]})
    governance = submit_contract(
        client,
        "governance",
        "governance.s.py",
        {"membership_contract_name": "validators"},
    )
    environment = {"now": Datetime(2026, 1, 1), "block_num": 10}
    governance.propose_state_patch(
        patch_id="reviewed-patch",
        bundle_hash="a" * 64,
        activation_height=30,
        signer=NODE1,
        environment=environment,
    )
    if status == "rejected":
        result = governance.vote(
            proposal_id=1, support=False, signer=NODE2, environment=environment
        )
    else:
        result = governance.expire_proposal(
            proposal_id=1,
            signer=NODE2,
            environment={"now": Datetime(2026, 3, 1), "block_num": 31},
        )
    assert result["status"] == status
    assert governance.get_patch(patch_id="reviewed-patch")["status"] == status
    assert client.raw_driver.get("governance.patches:reviewed-patch:status") == status
    assert (
        client.raw_driver.get("governance.scheduled_patches:30:reviewed-patch") is None
    )
