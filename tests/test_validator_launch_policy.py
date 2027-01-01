"""The validator-set launch policy: manual start, minimum stake, bounded churn."""

import hashlib
import json
from pathlib import Path

import pytest
from contracting.local import ContractingClient

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS_DIR = ROOT / "contracts"
NODE1 = "a1" * 32
NODE2 = "b2" * 32
CANDIDATES = [f"{index:02x}" * 32 for index in range(16, 22)]
# The payment at registration, the first part of a candidate's own stake.
FEE = 1


@pytest.fixture
def client(tmp_path):
    client = ContractingClient(storage_home=tmp_path)
    client.flush()
    return client


def _submit(client, name, args=None):
    if (
        name == "validators"
        and client.raw_driver.get("validator_penalties.__code__") is None
    ):
        client.submit(
            (CONTRACTS_DIR / "validator_penalties.s.py").read_text(),
            name="validator_penalties",
        )
    source = (CONTRACTS_DIR / f"{name}.s.py").read_text(encoding="utf-8")
    client.submit(source, name=name, constructor_args=args or {})
    return client.get_contract_proxy(name)


def _deploy(client, escrow=0, **policy):
    currency = _submit(client, "currency", {"initial_balances": {"founder": "11111111.1"}})
    if escrow:
        currency.transfer(amount=escrow, to="validators", signer="founder")
    for name in ("dao", "rewards"):
        _submit(client, name)
    _submit(client, "chi_cost", {"initial_rate": 20})
    validators = _submit(
        client,
        "validators",
        {"genesis_nodes": [NODE1, NODE2], "genesis_registration_fee": FEE, **policy},
    )
    return currency, validators


def _register(client, currency, validators, account, bond=0, delegated=0):
    """Register with `bond` as the whole own stake, or the fee if that is more.
    One token is left over."""
    fee = validators.registration_fee.get()
    bond = max(bond, fee)
    currency.transfer(amount=bond + 1, to=account, signer="founder")
    currency.approve(amount=bond, to="validators", signer=account)
    validators.register(signer=account)
    if bond > fee:
        validators.bond_self(amount=bond - fee, signer=account)
    if delegated:
        currency.transfer(amount=delegated, to="delegator", signer="founder")
        currency.approve(amount=delegated, to="validators", signer="delegator")
        validators.delegate(validator=account, amount=delegated, signer="delegator")


def _funded_manual(client, **policy):
    bond = max(policy.get("min_self_bond", 0), policy.get("min_total_bond", 0))
    return _deploy(
        client, escrow=2 * bond, genesis_self_bonds={NODE1: bond, NODE2: bond}, **policy
    )


def test_filling_empty_slots_counts_against_the_churn_limit(client):
    currency, validators = _deploy(
        client,
        selection_mode="auto_top_n",
        max_validators=7,
        max_active_set_churn=2,
        max_new_power_bps=10000,
    )
    for account in CANDIDATES[:5]:
        _register(client, currency, validators, account, bond=10)

    result = validators.rebalance(signer=NODE1, environment={"block_num": 1})

    assert len(result["activated"]) == 2
    assert len(validators.get_members()) == 4
    validators.rebalance(signer=NODE1, environment={"block_num": 2})
    assert len(validators.get_members()) == 6


def test_a_zero_churn_limit_admits_no_one_automatically(client):
    currency, validators = _deploy(
        client, selection_mode="auto_top_n", max_active_set_churn=0
    )
    _register(client, currency, validators, CANDIDATES[0], bond=10)

    validators.rebalance(signer=NODE1, environment={"block_num": 1})

    assert sorted(validators.get_members()) == [NODE1, NODE2]


def test_manual_add_member_requires_the_minimum_stake(client):
    currency, validators = _funded_manual(client, min_self_bond=100, min_total_bond=300)
    candidate = CANDIDATES[0]
    _register(client, currency, validators, candidate, bond=99, delegated=500)
    with pytest.raises(AssertionError, match="minimum self bond"):
        validators.propose_vote(type_of_vote="add_member", arg=candidate, signer=NODE1)

    currency.transfer(amount=1, to=candidate, signer="founder")
    currency.approve(amount=1, to="validators", signer=candidate)
    validators.bond_self(amount=1, signer=candidate)
    validators.propose_vote(type_of_vote="add_member", arg=candidate, signer=NODE1)
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert candidate in validators.get_members()


def test_manual_add_member_requires_the_minimum_total_bond(client):
    currency, validators = _funded_manual(client, min_self_bond=100, min_total_bond=300)
    _register(client, currency, validators, CANDIDATES[0], bond=100, delegated=199)

    with pytest.raises(AssertionError, match="minimum total bond"):
        validators.propose_vote(
            type_of_vote="add_member", arg=CANDIDATES[0], signer=NODE1
        )


def test_an_add_member_vote_is_rejected_when_the_stake_fell_below_the_minimum(client):
    currency, validators = _funded_manual(client, min_self_bond=100)
    candidate = CANDIDATES[0]
    _register(client, currency, validators, candidate, bond=100)
    validators.propose_vote(type_of_vote="add_member", arg=candidate, signer=NODE1)
    validators.unbond_self(amount=1, signer=candidate)

    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert result["status"] == "rejected"
    assert candidate not in validators.get_members()


def _mainnet_validator_args():
    bundle = json.loads((CONTRACTS_DIR / "contracts_mainnet.json").read_text())
    [validators] = [c for c in bundle["contracts"] if c["name"] == "validators"]
    return validators["constructor_args"]


def test_mainnet_starts_manual_with_a_minimum_stake():
    args = _mainnet_validator_args()

    assert args["selection_mode"] == "manual"
    assert args["min_self_bond"] > 0
    assert args["min_total_bond"] >= args["min_self_bond"]
    assert args["max_active_set_churn"] >= 1


def test_mainnet_registrants_cannot_take_the_set(client):
    """rv-genesis' sybil scenario: twelve fresh registrants with the least stake."""
    args = _mainnet_validator_args()
    escrow = sum(args["genesis_self_bonds"].values())
    currency = _submit(
        client, "currency", {"initial_balances": {"founder": 11111111, "validators": escrow}}
    )
    for name in ("dao", "rewards"):
        _submit(client, name)
    _submit(client, "chi_cost", {"initial_rate": 20})
    validators = _submit(client, "validators", args)
    boot = args["genesis_nodes"][0]
    fee = args["genesis_registration_fee"]
    for index in range(1, 13):
        attacker = f"{index:02x}" * 32
        currency.transfer(amount=fee, to=attacker, signer="founder")
        currency.approve(amount=fee, to="validators", signer=attacker)
        validators.register(signer=attacker, environment={"block_num": 10})

    with pytest.raises(AssertionError, match="Auto selection disabled"):
        validators.rebalance(signer="sys", environment={"block_num": 1440})
    with pytest.raises(AssertionError, match="Validators only"):
        validators.propose_vote(
            type_of_vote="add_member", arg="01" * 32, signer="01" * 32
        )
    with pytest.raises(AssertionError, match="minimum total bond"):
        validators.propose_vote(type_of_vote="add_member", arg="01" * 32, signer=boot)
    assert validators.get_members() == [boot]


def test_switching_from_manual_to_automatic_selection_is_one_policy_vote(client):
    currency, validators = _funded_manual(
        client, min_self_bond=100, max_validators=5, max_new_power_bps=10000
    )
    for node in (NODE1, NODE2):
        currency.transfer(amount=100, to=node, signer="founder")
        currency.approve(amount=100, to="validators", signer=node)
        validators.bond_self(amount=100, signer=node)
    for account in CANDIDATES[:3]:
        _register(client, currency, validators, account, bond=100)

    validators.propose_vote(
        type_of_vote="update_policy", arg={"selection_mode": "auto_top_n"}, signer=NODE1
    )
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    members = validators.get_members()
    assert NODE1 in members and NODE2 in members
    # The switch's own rebalance admits at most the churn limit (1).
    assert len(members) == 3


def _fill_selection_pool(client, currency, validators, stake_order="increasing"):
    accounts = [
        f"{index:064x}" for index in range(1, 65 - len(validators.get_members()))
    ]
    for index, account in enumerate(accounts):
        bond = 100
        if stake_order == "increasing":
            bond += index
        elif stake_order == "decreasing":
            bond += len(accounts) - index
        _register(client, currency, validators, account, bond=bond)
    return accounts


def test_full_selection_pool_refuses_registration_without_taking_the_fee(client):
    currency, validators = _deploy(client)
    accounts = _fill_selection_pool(client, currency, validators)
    extra = "ff" * 32
    currency.transfer(amount=FEE, to=extra, signer="founder")
    currency.approve(amount=FEE, to="validators", signer=extra)

    with pytest.raises(AssertionError, match="Validator selection pool full"):
        validators.register(signer=extra)

    assert currency.balance_of(address=extra) == FEE
    assert len(validators.get_pending_candidates()) == 62
    validators.unregister(signer=accounts[-1])
    validators.register(signer=extra)
    assert currency.balance_of(address=extra) == 0
    assert len(validators.get_pending_candidates()) == 62


@pytest.mark.parametrize("jailed", [False, True])
def test_a_vote_evicts_a_candidate_from_a_full_selection_pool(client, jailed):
    currency, validators = _deploy(client)
    squatter = _fill_selection_pool(client, currency, validators)[0]
    if jailed:
        validators.propose_vote(
            type_of_vote="jail_member", arg={"member": squatter}, signer=NODE1
        )
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    extra = "ff" * 32
    currency.transfer(amount=FEE, to=extra, signer="founder")
    currency.approve(amount=FEE, to="validators", signer=extra)
    with pytest.raises(AssertionError, match="Validator selection pool full"):
        validators.register(signer=extra)

    validators.propose_vote(type_of_vote="remove_member", arg=squatter, signer=NODE1)
    validators.vote(proposal_id=1 + jailed, vote="yes", signer=NODE2)

    record = validators.get_validator(account=squatter)
    assert record["status"] == "removed"
    # The whole own stake waits like any other unbond.
    assert currency.balance_of(address=squatter) == 1
    assert record["self_bond"] == 0
    assert len(validators.get_pending_unbond_ids(owner=squatter)) == 1
    assert sorted(validators.get_members()) == [NODE1, NODE2]
    validators.register(signer=extra)
    assert validators.get_validator(account=extra)["status"] == "pending"


def test_a_removal_vote_is_rejected_once_the_candidate_withdrew(client):
    currency, validators = _deploy(client)
    _register(client, currency, validators, CANDIDATES[0])
    validators.propose_vote(
        type_of_vote="remove_member", arg=CANDIDATES[0], signer=NODE1
    )
    validators.unregister(signer=CANDIDATES[0])

    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)

    assert result["status"] == "rejected"
    assert validators.get_validator(account=CANDIDATES[0])["status"] == "withdrawn"


def test_a_removal_vote_needs_a_known_validator(client):
    _, validators = _deploy(client)
    with pytest.raises(AssertionError, match="Unknown validator"):
        validators.propose_vote(
            type_of_vote="remove_member", arg="ff" * 32, signer=NODE1
        )


def test_genesis_refuses_a_validator_set_above_the_selection_pool_limit(client):
    _submit(client, "currency", {"initial_balances": {"founder": "11111111.1"}})
    with pytest.raises(AssertionError, match="Validator selection pool full"):
        _submit(
            client,
            "validators",
            {
                "genesis_nodes": [f"{index:064x}" for index in range(65)],
                "genesis_registration_fee": 1000,
            },
        )


def test_governance_cannot_raise_max_validators_past_the_selection_pool_limit(client):
    _, validators = _deploy(client)
    with pytest.raises(AssertionError, match="max_validators is above its maximum"):
        validators.propose_vote(
            type_of_vote="update_policy", arg={"max_validators": 65}, signer=NODE1
        )


def test_unjailing_a_withdrawn_validator_does_not_restore_its_registration(client):
    currency, validators = _deploy(
        client,
        max_new_power_bps=10000,
        downtime_unjail_cooldown_hours=0,
        downtime_jail_blocks=1,
        genesis_nodes=[NODE1, NODE2, "c3" * 32, "d4" * 32],
    )
    _fill_selection_pool(client, currency, validators)
    validators.record_liveness(
        absent=[NODE1],
        signer="__liveness_driver__",
        environment={"block_num": 1},
    )
    validators.unregister(signer=NODE1)
    extra = "ff" * 32
    _register(client, currency, validators, extra)

    record = validators.unjail(signer=NODE1)

    assert record["jailed"] is False
    assert record["status"] == "withdrawn"
    assert NODE1 not in validators.get_members()
    assert len(validators.get_pending_candidates()) == 61
    with pytest.raises(AssertionError, match="Validator selection pool full"):
        validators.register(signer=NODE1)
    validators.unregister(signer=extra)
    currency.transfer(amount=FEE, to=NODE1, signer="founder")
    currency.approve(amount=FEE, to="validators", signer=NODE1)
    validators.register(signer=NODE1)
    assert validators.get_validator(account=NODE1)["status"] == "pending"


@pytest.mark.parametrize("exit_by", ["withdrawal", "removal vote"])
def test_a_downtime_jail_takes_no_stake_after_the_exit(client, exit_by):
    currency, validators = _deploy(
        client,
        genesis_nodes=[NODE1, NODE2, "c3" * 32, "d4" * 32],
        downtime_jail_blocks=1,
    )
    currency.transfer(amount=20, to=NODE1, signer="founder")
    currency.approve(amount=20, to="validators", signer=NODE1)
    validators.record_liveness(
        absent=[NODE1], signer="__liveness_driver__", environment={"block_num": 1}
    )
    # Before the exit the validator may top up its bond to return.
    validators.bond_self(amount=10, signer=NODE1)
    if exit_by == "withdrawal":
        validators.unregister(signer=NODE1)
    else:
        validators.propose_vote(type_of_vote="remove_member", arg=NODE1, signer=NODE2)
        for voter in ("c3" * 32, "d4" * 32):
            validators.vote(proposal_id=1, vote="yes", signer=voter)
    balance = currency.balance_of(address=NODE1)

    with pytest.raises(AssertionError, match="Bonding closed"):
        validators.bond_self(amount=10, signer=NODE1)
    currency.approve(amount=10, to="validators", signer="founder")
    with pytest.raises(AssertionError, match="Closed"):
        validators.delegate(validator=NODE1, amount=10, signer="founder")

    record = validators.get_validator(account=NODE1)
    assert record["status"] in ("withdrawn", "removed")
    assert record["self_bond"] == 0
    assert currency.balance_of(address=NODE1) == balance


@pytest.mark.parametrize("power_mode", ["equal", "requested", "stake_weighted"])
@pytest.mark.parametrize("stake_order", ["increasing", "decreasing", "equal"])
def test_full_pool_deciding_vote_and_rebalance_fit_the_transaction_chi_cap(
    client, power_mode, stake_order
):
    currency, validators = _deploy(client)
    accounts = _fill_selection_pool(client, currency, validators, stake_order)
    # Reverse-ranked, already-ranked and tied stakes exercise both insertion
    # extremes. This vote admits all 62 eligible newcomers in one transaction.
    validators.propose_vote(
        type_of_vote="update_policy",
        arg={
            "selection_mode": "auto_top_n",
            "power_mode": power_mode,
            "max_validators": 64,
            "max_active_set_churn": 64,
            "max_new_power_bps": 10000,
        },
        signer=NODE1,
    )
    deciding_vote = validators.vote(
        proposal_id=1,
        vote="yes",
        signer=NODE2,
        environment={"block_num": 1},
        metering=True,
        chi=200_000,
        return_full_output=True,
    )

    assert deciding_vote["status_code"] == 0, deciding_vote["result"]
    assert deciding_vote["result"]["status"] == "approved"
    assert deciding_vote["chi_used"] < 180_000
    ranked = list(reversed(accounts)) if stake_order == "increasing" else accounts
    assert validators.get_members() == ranked + [NODE1, NODE2]

    # Exercise all 64 active validators, then the largest possible set shrink.
    for block, limit in [(2, 64), (3, 1)]:
        client.raw_driver.set("validators.config:max_validators", limit)
        rebalance = validators.rebalance(
            signer=NODE1,
            environment={"block_num": block},
            metering=True,
            chi=200_000,
            return_full_output=True,
        )
        assert rebalance["status_code"] == 0, rebalance["result"]
        assert rebalance["chi_used"] < 180_000
        assert len(rebalance["result"]["selected"]) == limit


@pytest.mark.parametrize("power_mode", ["equal", "requested", "stake_weighted"])
def test_full_pool_can_replace_every_incumbent_within_the_chi_cap(client, power_mode):
    currency, validators = _deploy(
        client,
        selection_mode="auto_top_n",
        power_mode=power_mode,
        max_validators=32,
        max_active_set_churn=32,
        max_new_power_bps=10000,
    )
    accounts = _fill_selection_pool(client, currency, validators)
    validators.rebalance(signer=NODE1, environment={"block_num": 1})
    incumbents = validators.get_members()
    challengers = [
        account for account in accounts + [NODE1, NODE2] if account not in incumbents
    ]
    assert len(incumbents) == len(challengers) == 32
    for account in challengers:
        currency.transfer(amount=1000, to=account, signer="founder")
        currency.approve(amount=1000, to="validators", signer=account)
        validators.bond_self(amount=1000, signer=account)

    result = validators.rebalance(
        signer=NODE1,
        environment={"block_num": 2},
        metering=True,
        chi=200_000,
        return_full_output=True,
    )

    assert result["status_code"] == 0, result["result"]
    assert result["chi_used"] < 180_000
    assert set(result["result"]["activated"]) == set(challengers)
    assert set(result["result"]["deactivated"]) == set(incumbents)


@pytest.mark.parametrize("power_mode", ["equal", "requested", "stake_weighted"])
def test_full_validator_set_can_govern_its_largest_rebalance_within_the_chi_cap(
    client, power_mode
):
    nodes = [f"{index:064x}" for index in range(64)]
    _, validators = _deploy(
        client,
        genesis_nodes=nodes,
        selection_mode="auto_top_n",
        max_validators=64,
        power_mode=power_mode,
    )
    validators.propose_vote(
        type_of_vote="update_policy",
        arg={"max_validators": 1},
        signer=nodes[0],
    )

    for node in nodes[1:52]:
        deciding_vote = validators.vote(
            proposal_id=1,
            vote="yes",
            signer=node,
            metering=True,
            chi=200_000,
            return_full_output=True,
        )
        assert deciding_vote["status_code"] == 0, deciding_vote["result"]
        assert deciding_vote["chi_used"] < 180_000

    assert deciding_vote["result"]["status"] == "approved"
    assert validators.get_members() == nodes[:1]


def test_genesis_binds_mldsa_keys_to_separate_operator_accounts(client):
    keys = {NODE1: "ac" * 1952, NODE2: "bd" * 1952}
    _, validators = _deploy(client, genesis_consensus_keys=keys)
    assert sorted(validators.get_members()) == [NODE1, NODE2]
    assert client.raw_driver.get("validators.consensus_key_type") == "ml_dsa_65"
    for account, key in keys.items():
        address = hashlib.sha256(bytes.fromhex(key)).hexdigest()[:40]
        assert (
            client.raw_driver.get(f"validators.consensus_public_keys:{account}") == key
        )
        assert client.raw_driver.get(f"validators.consensus_keys:{address}") == account
        old_address = hashlib.sha256(bytes.fromhex(account)).hexdigest()[:40]
        assert client.raw_driver.get(f"validators.consensus_keys:{old_address}") is None


@pytest.mark.parametrize(
    "keys",
    [
        {},
        {NODE1: "ac" * 1952},
        {NODE1: "ac" * 1952, NODE2: "ac" * 1952},
        {NODE1: "ac" * 1952, NODE2: "bd" * 1952, CANDIDATES[0]: "ac" * 1952},
        {NODE1: "ac" * 1952, NODE2: "BD" * 1952},
        {NODE1: "ac" * 1952, NODE2: NODE2},
        {NODE1: "ac" * 1952, NODE2: "00" * 1951 + "xx"},
        {NODE1: "ac" * 1952, NODE2: "00" * 1951 + "  "},
    ],
)
def test_invalid_genesis_consensus_bindings_fail_closed(client, keys):
    with pytest.raises(
        (AssertionError, RuntimeError), match="[Cc]onsensus|hexadecimal"
    ):
        _deploy(client, genesis_consensus_keys=keys)


def test_candidate_proves_key_ownership_for_this_chain_and_retains_binding(client):
    from pqcrypto.sign import ml_dsa_65

    account, other = CANDIDATES[:2]
    chain = "validator-proof-local"
    key_bytes, secret = ml_dsa_65.generate_keypair()
    key = key_bytes.hex()
    key_address = hashlib.sha256(key_bytes).hexdigest()[:40]
    currency, validators = _deploy(
        client, genesis_consensus_keys={NODE1: "ac" * 1952, NODE2: "bd" * 1952}
    )
    client.raw_driver.set("_accounts.policy", {"version": 2, "transition_chi": 100})
    client.raw_driver.commit()
    for member in (account, other):
        currency.transfer(amount=2000, to=member, signer="founder")
        currency.approve(amount=2000, to="validators", signer=member)

    def register(member, network, signature, **overrides):
        validators.register(
            signer=member,
            environment={"chain_id": network},
            consensus_public_key=overrides.get("key", key),
            consensus_proof=signature,
        )

    message = f"xian-validator-key-v1\n{chain}\n{account}\n{key}".encode()
    proof = ml_dsa_65.sign(secret, message).hex()
    for member, network in [(other, chain), (account, chain + "-other")]:
        with pytest.raises(AssertionError, match="possession"):
            register(member, network, proof)
    with pytest.raises(AssertionError, match="possession"):
        register(account, chain, "00" * 3309)
    with pytest.raises(AssertionError, match="possession"):
        register(account, chain, None)
    assert currency.balance_of(address=account) == 2000
    assert client.raw_driver.get(f"validators.consensus_keys:{key_address}") is None

    currency.transfer(amount=30000, to=account, signer="founder")
    # The entire contract call, including checking possession and indexing the
    # key, must fit the canonical local transaction budget.
    result = validators.register(
        signer=account,
        environment={"chain_id": chain},
        consensus_public_key=key,
        consensus_proof=proof,
        chi=200000,
        metering=True,
        return_full_output=True,
    )
    assert result["status_code"] == 0, result["result"]
    assert 0 < result["chi_used"] < 200000
    assert client.raw_driver.get(f"validators.consensus_keys:{key_address}") == account
    validators.unregister(signer=account)
    # A second account that can have the same key sign cannot take its historical binding.
    other_message = f"xian-validator-key-v1\n{chain}\n{other}\n{key}".encode()
    with pytest.raises(AssertionError, match="already registered"):
        register(other, chain, ml_dsa_65.sign(secret, other_message).hex())
    with pytest.raises(AssertionError, match="immutable"):
        register(account, chain, None, key="ef" * 1952)
    validators.register(signer=account)
    assert client.raw_driver.get(f"validators.consensus_public_keys:{account}") == key


def test_legacy_registration_rejects_separate_consensus_credentials(client):
    currency, validators = _deploy(client)
    member = CANDIDATES[0]
    currency.transfer(amount=1000, to=member, signer="founder")
    currency.approve(amount=1000, to="validators", signer=member)
    with pytest.raises(AssertionError, match="ML-DSA-65"):
        validators.register(consensus_public_key="ab" * 1952, signer=member)
    with pytest.raises(AssertionError, match="ML-DSA-65"):
        validators.register(consensus_proof="00" * 3309, signer=member)
    validators.register(signer=member)
    assert client.raw_driver.get(f"validators.consensus_public_keys:{member}") is None


def _admit(client, currency, validators, **stake):
    member = CANDIDATES[0]
    _register(client, currency, validators, member, **stake)
    validators.update_registration(requested_validator_power=12, signer=member)
    validators.propose_vote(type_of_vote="add_member", arg=member, signer=NODE1)
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    return member


def test_manual_seat_limit_rechecked_at_deciding_vote(client):
    currency, validators = _deploy(client, max_validators=3)
    for member in CANDIDATES[:2]:
        _register(client, currency, validators, member)
        validators.propose_vote(type_of_vote="add_member", arg=member, signer=NODE1)
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    stale = validators.vote(proposal_id=2, vote="yes", signer=NODE2)
    assert stale["status"] == "rejected"
    assert validators.get_members() == [NODE1, NODE2, CANDIDATES[0]]
    with pytest.raises(AssertionError, match="seat"):
        validators.propose_vote(
            type_of_vote="add_member", arg=CANDIDATES[1], signer=NODE1
        )


def test_manual_equal_power_is_enforced(client):
    currency, validators = _deploy(client)
    member = _admit(client, currency, validators)
    assert validators.member_weight(account=member) == 10
    assert validators.get_validator(account=member)["requested_power"] == 12
    with pytest.raises(AssertionError, match="requested"):
        validators.propose_vote(
            type_of_vote="set_member_power",
            arg={"member": member, "power": 12},
            signer=NODE1,
        )


@pytest.mark.parametrize("mode", ["manual", "hybrid", "auto_top_n"])
@pytest.mark.parametrize(
    "delegated, remaining, floor", [(201, 100, "self"), (199, 101, "total")]
)
def test_active_bond_floors_until_exit(client, mode, delegated, remaining, floor):
    currency, validators = _deploy(
        client,
        selection_mode=mode,
        min_self_bond=100,
        min_total_bond=300,
        power_mode="stake_weighted",
        default_node_power=300,
        genesis_self_bonds={NODE1: 300, NODE2: 300},
        escrow=600,
    )
    currency.approve(amount=delegated, to="validators", signer="founder")
    validators.delegate(validator=NODE1, amount=delegated, signer="founder")
    validators.unbond_self(amount=300 - remaining, signer=NODE1)
    # Only manual voting power follows stake between rebalances.
    expected_power = remaining + delegated if mode == "manual" else 300
    for leaving in (False, True):
        if leaving:
            validators.announce_leave(signer=NODE1)
        with pytest.raises(AssertionError, match=f"minimum {floor} bond"):
            validators.unbond_self(amount=1, signer=NODE1)
        assert validators.get_validator(account=NODE1)["self_bond"] == remaining
        assert validators.get_pending_unbond_ids(owner=NODE1) == [1]
        assert validators.member_weight(account=NODE1) == expected_power
        assert NODE1 in validators.get_members()

    validators.undelegate(validator=NODE1, amount=delegated, signer="founder")
    assert validators.get_pending_unbond_ids(owner="founder") == [2]
    assert (NODE1 in validators.get_members()) == (mode != "manual")


@pytest.mark.parametrize("mode", ["manual", "hybrid", "auto_top_n"])
def test_last_member_cannot_withdraw_to_the_candidate_minimum(client, mode):
    currency, validators = _deploy(
        client,
        selection_mode=mode,
        genesis_nodes=[NODE1],
        genesis_self_bonds={NODE1: 300},
        escrow=300,
        genesis_registration_fee=100,
        min_self_bond=100,
        min_total_bond=300,
    )
    _register(client, currency, validators, NODE2, bond=300)
    with pytest.raises(AssertionError, match="minimum total bond"):
        validators.unbond_self(amount=200, signer=NODE1)
    assert validators.get_members() == [NODE1]
    assert validators.get_pending_unbond_ids(owner=NODE1) == []

    validators.unbond_self(amount=200, signer=NODE2)
    assert validators.get_validator(account=NODE2)["self_bond"] == 100


def test_manual_delegator_can_withdraw_and_underfunded_member_loses_seat(client):
    currency, validators = _funded_manual(client, min_total_bond=300)
    member = _admit(client, currency, validators, bond=100, delegated=200)
    validators.undelegate(validator=member, amount=1, signer="delegator")
    assert sorted(validators.get_members()) == [NODE1, NODE2]
    assert validators.get_validator(account=member)["status"] == "approved"
    assert validators.get_pending_unbond_ids(owner="delegator") == [1]


def test_manual_policy_rechecks_existing_members_and_resets_weight(client):
    _, validators = _deploy(client, power_mode="requested", genesis_powers={NODE2: 12})
    for change in ({"max_validators": 1}, {"min_total_bond": 1}, {"min_self_bond": 1}):
        with pytest.raises(AssertionError, match="active"):
            validators.propose_vote(
                type_of_vote="update_policy", arg=change, signer=NODE1
            )
    new_power = {"member": NODE1, "power": 15}
    validators.propose_vote(
        type_of_vote="set_member_power", arg=new_power, signer=NODE1
    )
    validators.propose_vote(
        type_of_vote="update_policy", arg={"power_mode": "equal"}, signer=NODE1
    )
    validators.vote(proposal_id=2, vote="yes", signer=NODE2)
    assert (
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)["status"] == "rejected"
    )
    assert validators.total_member_weight() == 20


def test_manual_genesis_enforces_cap(client):
    with pytest.raises(AssertionError, match="max_validators"):
        _deploy(client, max_validators=1)


def test_manual_genesis_rejects_power_mismatch(client):
    with pytest.raises(AssertionError, match="power mode"):
        _deploy(client, genesis_powers={NODE2: 12})


def test_manual_genesis_bonds_must_be_backed(client):
    with pytest.raises(AssertionError, match="escrow"):
        _deploy(client, min_self_bond=100, genesis_self_bonds={NODE1: 100, NODE2: 100})


def test_validator_ir_reserve():
    from xian_compiler_core import compile_contract_source

    for name in ("validators", "validator_penalties"):
        source = (CONTRACTS_DIR / f"{name}.s.py").read_text()
        compiled = compile_contract_source(name, source, vm_profile="xian_vm_v2")
        assert len(compiled["vm_ir_json"].encode()) <= 980 * 1024, name


def test_manual_positive_floor_requires_genesis_funding(client):
    with pytest.raises(AssertionError, match="minimum self bond"):
        _deploy(client, min_self_bond=1)


def test_manual_slash_retains_sole_member_until_bonded_replacement(client):
    currency, validators = _deploy(
        client,
        genesis_nodes=[NODE1],
        max_validators=1,
        min_self_bond=100,
        genesis_self_bonds={NODE1: 100},
        escrow=100,
    )
    validators.propose_vote(
        type_of_vote="slash_member",
        arg={"member": NODE1, "slash_bps": 100},
        signer=NODE1,
    )
    assert validators.get_members() == [NODE1]
    assert validators.get_validator(account=NODE1)["meets_min_bonds"] is False
    _register(client, currency, validators, NODE2, bond=100)
    validators.propose_vote(type_of_vote="add_member", arg=NODE2, signer=NODE1)
    assert validators.get_members() == [NODE2]
    assert validators.get_validator(account=NODE1)["status"] == "approved"


def test_manual_weight_tracks_bonds_and_delegations(client):
    currency, validators = _deploy(
        client, power_mode="stake_weighted", default_node_power=1
    )
    member = _admit(client, currency, validators, bond=100, delegated=20)
    assert validators.member_weight(account=member) == 120
    validators.undelegate(validator=member, amount=20, signer="delegator")
    assert validators.member_weight(account=member) == 100
    validators.unbond_self(amount=10, signer=member)
    assert validators.member_weight(account=member) == 90
    currency.transfer(amount=20, to="delegator", signer="founder")
    currency.approve(amount=20, to="validators", signer="delegator")
    validators.delegate(validator=member, amount=20, signer="delegator")
    assert validators.member_weight(account=member) == 110
    currency.transfer(amount=5, to=member, signer="founder")
    currency.approve(amount=5, to="validators", signer=member)
    validators.bond_self(amount=5, signer=member)
    assert validators.member_weight(account=member) == 115


def test_stale_manual_cap_vote_cannot_overfill_set(client):
    currency, validators = _deploy(client)
    _register(client, currency, validators, CANDIDATES[0])
    validators.propose_vote(
        type_of_vote="update_policy", arg={"max_validators": 2}, signer=NODE1
    )
    validators.propose_vote(type_of_vote="add_member", arg=CANDIDATES[0], signer=NODE1)
    validators.vote(proposal_id=2, vote="yes", signer=NODE2)
    result = validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    assert result["status"] == "rejected"
    assert validators.get_policy_config()["max_validators"] == 5


def test_manual_batched_penalty_demotes_at_live_deduction(client):
    currency, validators = _funded_manual(client, min_self_bond=100)
    currency.transfer(amount=1, to=NODE1, signer="founder")
    currency.approve(amount=1, to="validators", signer=NODE1)
    validators.bond_self(amount=1, signer=NODE1)
    validators.unbond_self(amount=1, signer=NODE1)
    validators.propose_vote(
        type_of_vote="slash_member",
        arg={"member": NODE1, "slash_bps": 100, "infraction_height": 0},
        signer=NODE1,
    )
    validators.vote(proposal_id=1, vote="yes", signer=NODE2)
    assert sorted(validators.get_members()) == [NODE1, NODE2]
    penalties = client.get_contract_proxy("validator_penalties")
    for _ in range(6):
        result = penalties.process_pending_slashes(
            max_work=1, signer="__penalty_driver__"
        )
        if validators.get_validator(account=NODE1)["self_bond"] == 99:
            break
    assert result["pending_jobs"] == 1
    assert validators.get_members() == [NODE2]
    assert validators.member_weight(account=NODE1) == 0
    assert (
        penalties.process_pending_slashes(signer="__penalty_driver__")["pending_jobs"]
        == 0
    )


def test_manual_admission_waits_for_pending_penalty(client):
    currency, validators = _deploy(client)
    candidate = CANDIDATES[0]
    _register(client, currency, validators, candidate, bond=110)
    validators.unbond_self(amount=10, signer=candidate)
    validators.propose_vote(type_of_vote="add_member", arg=candidate, signer=NODE1)
    validators.propose_vote(
        type_of_vote="slash_member",
        arg={"member": candidate, "slash_bps": 100, "infraction_height": 0},
        signer=NODE1,
    )
    validators.vote(proposal_id=2, vote="yes", signer=NODE2)
    with pytest.raises(AssertionError, match="penalty pending"):
        validators.propose_vote(type_of_vote="add_member", arg=candidate, signer=NODE1)
    assert (
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)["status"] == "rejected"
    )


@pytest.mark.parametrize(
    "change", [{"max_validators": 1}, {"min_self_bond": 1}, {"min_total_bond": 1}]
)
def test_switch_to_manual_requires_compliant_roster(client, change):
    _, validators = _deploy(client, selection_mode="auto_top_n")
    with pytest.raises(AssertionError, match="active"):
        validators.propose_vote(
            type_of_vote="update_policy",
            arg={"selection_mode": "manual", **change},
            signer=NODE1,
        )


def test_manual_healthy_sole_member_keeps_its_seat(client):
    currency, validators = _deploy(client, genesis_nodes=[NODE1], max_validators=1)
    _register(client, currency, validators, NODE2, bond=100)
    with pytest.raises(AssertionError, match="seat"):
        validators.propose_vote(type_of_vote="add_member", arg=NODE2, signer=NODE1)
    assert validators.get_members() == [NODE1]


def test_manual_policy_accepts_exact_total_with_delegations(client):
    currency, validators = _deploy(
        client, genesis_self_bonds={NODE1: 0, NODE2: 100}, escrow=100
    )
    currency.transfer(amount=100, to="delegator", signer="founder")
    currency.approve(amount=100, to="validators", signer="delegator")
    validators.delegate(validator=NODE1, amount=100, signer="delegator")
    validators.propose_vote(
        type_of_vote="update_policy", arg={"min_total_bond": 100}, signer=NODE1
    )
    assert (
        validators.vote(proposal_id=1, vote="yes", signer=NODE2)["status"] == "approved"
    )


@pytest.mark.parametrize("bond", [True, -1])
def test_manual_genesis_rejects_bad_bond(client, bond):
    with pytest.raises(AssertionError, match="Invalid genesis self bond"):
        _deploy(client, genesis_self_bonds={NODE1: bond, NODE2: 10})
