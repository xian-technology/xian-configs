"""The bonus of the first validators: their stake at once, their own after a year."""

import random
from decimal import Decimal

import pytest
from test_validator_stake import FEE, FOUNDERS, MEMBER, MINIMUM, START, Chain
from xian_runtime_types.time import Timedelta

FIRST, SECOND = FOUNDERS[:2]
BONUS = 500_000
FREE_AT = START + Timedelta(days=365)


@pytest.fixture
def chain(tmp_path):
    return Chain(tmp_path, genesis_bonuses=dict.fromkeys(FOUNDERS, BONUS))


def add_own(chain, amount, account=FIRST):
    chain.fund(account, amount)
    chain.call("bond_self", account, amount=amount)


def locked(chain, account=FIRST):
    return chain.call("get_validator", account, account=account)["locked_bonus"]


def test_the_bonus_counts_as_own_stake_and_is_shown_with_its_date(chain):
    record = chain.call("get_validator", FIRST, account=FIRST)

    assert record["self_bond"] == record["total_bond"] == BONUS
    assert record["meets_min_bonds"] is True
    assert record["locked_bonus"] == BONUS
    assert record["locked_bonus_until"] == FREE_AT
    assert sorted(chain.validators.get_members()) == sorted(FOUNDERS)
    chain.check_escrow()


def test_own_stake_above_the_bonus_stays_free_and_the_bonus_does_not_move(chain):
    add_own(chain, 7)
    with pytest.raises(AssertionError, match="bonus"):
        chain.call("unbond_self", FIRST, amount=8)
    chain.call("unbond_self", FIRST, amount=7)

    assert [unbond["amount"] for unbond in chain.unbonds(FIRST)] == [7]
    with pytest.raises(AssertionError, match="bonus"):
        chain.call("unbond_self", FIRST, amount=1)


def test_delegated_stake_does_not_free_the_bonus(chain):
    chain.delegate(MINIMUM, validator=FIRST)

    with pytest.raises(AssertionError, match="bonus"):
        chain.call("unbond_self", FIRST, amount=1)


def test_a_lower_minimum_does_not_free_the_bonus(chain):
    chain.vote("update_policy", {"min_total_bond": 0, "min_self_bond": 0})

    with pytest.raises(AssertionError, match="bonus"):
        chain.call("unbond_self", FIRST, amount=1)


@pytest.mark.parametrize("way", ["removal", "leave", "withdrawal"])
def test_an_exit_in_the_first_year_returns_only_the_bonus(chain, way):
    add_own(chain, 70)
    if way == "withdrawal":
        # Jailed, a validator is a candidate and can leave without notice.
        chain.vote("jail_member", {"member": FIRST})
    chain.exit(way, FIRST)

    assert chain.balance("dao") == BONUS
    assert chain.balance(FIRST) == 0
    [unbond] = chain.unbonds(FIRST)
    assert unbond["amount"] == 70
    record = chain.call("get_validator", FIRST, account=FIRST)
    assert (record["self_bond"], record["locked_bonus"]) == (0, 0)
    assert record["locked_bonus_until"] is None
    chain.wait(days=14)
    chain.call("claim_unbond", FIRST, unbond_id=unbond["id"])
    assert chain.balance(FIRST) == 70
    chain.check_escrow()


def test_a_new_registration_brings_no_bonus_back(chain):
    chain.exit("removal", FIRST)
    chain.register(FIRST)

    assert locked(chain) == 0
    chain.exit("withdrawal", FIRST)
    assert chain.balance("dao") == BONUS
    assert [unbond["amount"] for unbond in chain.unbonds(FIRST)] == [FEE]
    chain.check_escrow()


@pytest.mark.parametrize("own", [0, 100_000])
def test_a_penalty_takes_the_same_part_of_bonus_and_own_stake(chain, own):
    if own:
        add_own(chain, own)
    chain.vote("slash_member", {"member": FIRST, "slash_bps": 500})

    assert chain.record(FIRST)["self_bond"] == (BONUS + own) * 95 // 100
    assert locked(chain) == BONUS * 95 // 100
    if own:
        with pytest.raises(AssertionError, match="bonus|minimum"):
            chain.call("unbond_self", FIRST, amount=own * 95 // 100 + 1)
    chain.exit("removal", FIRST)
    assert chain.balance("dao") == BONUS + own * 5 // 100
    assert [unbond["amount"] for unbond in chain.unbonds(FIRST)] == (
        [own * 95 // 100] if own else []
    )
    chain.check_escrow()


def test_a_penalty_in_parts_also_lowers_the_bonus(chain):
    add_own(chain, 100_000)
    chain.call("unbond_self", FIRST, amount=50_000)
    chain.vote("slash_member", {"member": FIRST, "slash_bps": 1000, "infraction_height": 0})
    # Until it is done, nothing can leave: no exit can outrun the penalty.
    with pytest.raises(AssertionError, match="penalty pending"):
        chain.exit("removal", FIRST)
    for _ in range(3):
        chain.next_block(seconds=1)

    assert locked(chain) == BONUS * 9 // 10
    assert chain.record(FIRST)["self_bond"] == (BONUS + 50_000) * 9 // 10
    assert chain.balance("dao") == (BONUS + 100_000) // 10
    chain.check_escrow()


def test_a_penalty_of_everything_leaves_no_bonus(chain):
    chain.vote("slash_member", {"member": FIRST, "slash_bps": 10_000})
    chain.exit("withdrawal", FIRST)

    assert chain.balance("dao") == BONUS
    assert chain.unbonds(FIRST) == []
    chain.check_escrow()


def test_a_demoted_validator_keeps_its_bonus_and_can_come_back(chain):
    chain.vote("slash_member", {"member": FIRST, "slash_bps": 1000})
    assert FIRST not in chain.validators.get_members()
    assert locked(chain) == 450_000
    with pytest.raises(AssertionError, match="bonus"):
        chain.call("unbond_self", FIRST, amount=1)

    add_own(chain, 50_000)
    assert chain.vote("add_member", FIRST)["status"] == "approved"

    assert FIRST in chain.validators.get_members()
    chain.now = FREE_AT
    chain.exit("removal", FIRST)
    assert [unbond["amount"] for unbond in chain.unbonds(FIRST)] == [MINIMUM]
    chain.check_escrow()


@pytest.mark.parametrize("late", [False, True])
def test_the_bonus_is_own_stake_from_the_end_of_the_year(chain, late):
    chain.now = START + Timedelta(seconds=365 * 86400 - (0 if late else 1))
    assert locked(chain) == (0 if late else BONUS)
    chain.exit("removal", FIRST)

    assert chain.balance("dao") == (0 if late else BONUS)
    assert [unbond["amount"] for unbond in chain.unbonds(FIRST)] == ([BONUS] if late else [])
    if late:
        with pytest.raises(AssertionError, match="anchor pending"):
            chain.call("claim_unbond", FIRST, unbond_id=1)
        chain.wait(days=13)
        with pytest.raises(AssertionError, match="still locked"):
            chain.call("claim_unbond", FIRST, unbond_id=1)
        chain.wait(days=1)
        chain.call("claim_unbond", FIRST, unbond_id=1)
        assert chain.balance(FIRST) == BONUS
    chain.check_escrow()


def test_after_the_year_the_policy_minimum_is_the_only_floor(chain):
    chain.now = FREE_AT
    chain.delegate(MINIMUM, validator=FIRST)
    chain.call("unbond_self", FIRST, amount=BONUS - FEE)
    # A later penalty and exit find only ordinary stake.
    chain.vote("slash_member", {"member": FIRST, "slash_bps": 100})
    chain.exit("removal", FIRST)

    assert chain.balance("dao") == (FEE + MINIMUM) // 100
    assert [unbond["amount"] for unbond in chain.unbonds(FIRST)] == [BONUS - FEE, FEE * 99 // 100]
    chain.check_escrow()


def test_a_penalty_of_a_validator_without_own_stake_after_the_year(chain):
    """The spent bonus must not break the penalty, which the node runs in a block."""
    chain.now = FREE_AT
    chain.vote("update_policy", {"min_total_bond": 0, "min_self_bond": 0})
    chain.delegate(100, validator=FIRST)
    chain.call("unbond_self", FIRST, amount=BONUS)
    chain.vote("slash_member", {"member": FIRST, "slash_bps": 1000})

    assert chain.record(FIRST)["total_delegated"] == 90
    chain.check_escrow()


def test_the_last_validator_keeps_the_bonus_and_cannot_leave(tmp_path):
    chain = Chain(
        tmp_path,
        genesis_nodes=[FIRST],
        genesis_self_bonds={FIRST: BONUS},
        genesis_bonuses={FIRST: BONUS},
    )
    chain.call("announce_leave", FIRST)
    chain.wait(days=8)

    with pytest.raises(AssertionError, match="last active validator"):
        chain.call("leave", FIRST)
    assert locked(chain) == BONUS


def test_only_named_validators_get_a_bonus(tmp_path):
    chain = Chain(
        tmp_path,
        genesis_self_bonds=dict.fromkeys(FOUNDERS, MINIMUM + 10),
        genesis_bonuses={FIRST: BONUS},
    )
    assert (locked(chain), locked(chain, SECOND)) == (BONUS, 0)
    chain.exit("removal", SECOND)
    assert chain.balance("dao") == 0
    assert [unbond["amount"] for unbond in chain.unbonds(SECOND)] == [MINIMUM + 10]


@pytest.mark.parametrize(
    "bonuses",
    [
        {MEMBER: 1},
        {FIRST: MINIMUM + 1},
        {FIRST: 0},
        {FIRST: -1},
        {FIRST: True},
        {FIRST: Decimal("0.5")},
    ],
)
def test_genesis_refuses_a_bonus_that_is_not_part_of_a_founders_stake(tmp_path, bonuses):
    with pytest.raises(AssertionError, match="Invalid genesis bonus"):
        Chain(tmp_path, genesis_bonuses=bonuses)


def test_a_network_without_a_bonus_shows_none(tmp_path):
    chain = Chain(tmp_path)
    record = chain.record(FIRST)

    assert (record["locked_bonus"], record["locked_bonus_until"]) == (0, None)
    assert not chain.client.raw_driver.items("validators.bonus")


@pytest.mark.parametrize("seed", range(6))
def test_random_histories_pay_each_token_once(tmp_path, seed):
    """Bonus and own stake against a small model: who got what in the end."""
    rng = random.Random(seed)
    chain = Chain(tmp_path, genesis_bonuses=dict.fromkeys(FOUNDERS, BONUS))
    bonus = dict.fromkeys(FOUNDERS, Decimal(BONUS))
    paid_in = dict.fromkeys(FOUNDERS, Decimal(0))
    taken = dict.fromkeys(FOUNDERS, Decimal(0))

    def attempt(function, *args, **kwargs):
        # A refused call changes nothing, and the escrow check below sees if one did.
        try:
            function(*args, **kwargs)
        except AssertionError:
            return False
        return True

    for _ in range(45):
        account = rng.choice(FOUNDERS)
        free = chain.now >= FREE_AT
        record = chain.call("get_validator", account, account=account)
        stake, held = Decimal(str(record["self_bond"])), Decimal(str(record["locked_bonus"]))
        assert held == (0 if free else bonus[account])
        action = rng.choice(["add", "add", "unbond", "slash", "exit", "register", "claim", "wait"])
        amount = rng.choice([1, 1000, 120_000, stake, stake - held, stake - held + 1])
        if action == "add" and record["status"] not in ("left", "removed", "withdrawn", ""):
            chain.fund(account, 1000)
            if attempt(chain.call, "bond_self", account, amount=1000):
                paid_in[account] += 1000
            else:
                chain.currency.transfer(amount=1000, to="spare", signer=account)
        elif action == "unbond":
            if attempt(chain.call, "unbond_self", account, amount=amount):
                assert amount <= stake - held
        elif action == "slash":
            rate = rng.choice([1, 500, 3333])
            height = rng.choice([None, 0])
            argument = {"member": account, "slash_bps": rate, "infraction_height": height}
            if len(chain.validators.get_members()) > 1 and attempt(
                chain.vote, "slash_member", argument
            ):
                for _ in range(3):
                    chain.next_block(seconds=1)
                if not free and stake:
                    after = Decimal(str(chain.record(account)["self_bond"]))
                    now_held = Decimal(str(locked(chain, account)))
                    assert abs(now_held - bonus[account] * after / stake) < Decimal("1e-20")
                    bonus[account] = now_held
        elif action == "exit":
            way = "removal" if account in chain.validators.get_members() else "withdrawal"
            before = chain.balance("dao")
            if len(chain.validators.get_members()) > 1 and attempt(chain.exit, way, account):
                assert chain.balance("dao") - before == held
                bonus[account] = Decimal(0)
        elif action == "register" and record["status"] in ("removed", "withdrawn"):
            chain.fund(account, FEE)
            chain.call("register", account)
            paid_in[account] += FEE
        elif action == "claim":
            for unbond in chain.unbonds(account):
                if attempt(chain.call, "claim_unbond", account, unbond_id=unbond["id"]):
                    taken[account] += Decimal(str(unbond["amount"]))
        else:
            chain.wait(days=rng.choice([1, 15, 80]))
        chain.check_escrow()
        if chain.now < FREE_AT:
            for founder in FOUNDERS:
                unbonding = sum(Decimal(str(u["amount"])) for u in chain.unbonds(founder))
                # In the first year nobody ever gets more out than it paid in.
                assert taken[founder] + unbonding <= paid_in[founder]
    chain.wait(days=400)
    for founder in FOUNDERS:
        assert chain.balance(founder) == taken[founder]
