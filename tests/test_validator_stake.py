"""One stake: the payment at registration is the first part of the self bond."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from contracting.local import ContractingClient
from xian_runtime_types.time import Datetime, Timedelta

CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts"
FOUNDERS = [f"{index:02x}" * 32 for index in range(160, 165)]
MEMBER = "b2" * 32
FEE = 100_000
MINIMUM = 500_000
START = Datetime(2027, 1, 1)


class Chain:
    """The contracts of a network with the launch policy, and a clock."""

    def __init__(self, path, **changes):
        self.client = ContractingClient(storage_home=path, environment={"now": START})
        self.client.flush()
        self.now, self.height = START, 1
        bundle = json.loads((CONTRACTS_DIR / "contracts_mainnet.json").read_text())
        [args] = [c["constructor_args"] for c in bundle["contracts"] if c["name"] == "validators"]
        args = {key: value for key, value in args.items() if key != "allow_unbonded_rehearsal"} | {
            "genesis_nodes": FOUNDERS,
            "genesis_powers": None,
            "genesis_reward_keys": None,
            "genesis_self_bonds": dict.fromkeys(FOUNDERS, MINIMUM),
        }
        args |= changes
        escrow = sum(args["genesis_self_bonds"].values())
        self.currency = self.submit(
            "currency", {"initial_balances": {"founder": 100_000_000, "validators": escrow}}
        )
        self.submit("dao")
        self.submit("rewards")
        self.submit("chi_cost", {"initial_rate": 20})
        self.penalties = self.submit("validator_penalties")
        self.validators = self.submit("validators", args)

    def submit(self, name, args=None):
        source = (CONTRACTS_DIR / f"{name}.s.py").read_text(encoding="utf-8")
        self.client.submit(source, name=name, constructor_args=args or {})
        return self.client.get_contract_proxy(name)

    def call(self, function, signer, **kwargs):
        environment = {"now": self.now, "block_num": self.height}
        return getattr(self.validators, function)(signer=signer, environment=environment, **kwargs)

    def next_block(self, **later):
        """End the block as the node does: open penalties and unbonding clocks move on."""
        for contract, function, driver in (
            (self.penalties, "process_pending_slashes", "__penalty_driver__"),
            (self.penalties, "process_time_anchors", "__stake_time_driver__"),
        ):
            getattr(contract, function)(
                signer=driver, environment={"now": self.now, "block_num": self.height}
            )
        self.height += 1
        self.now = self.now + Timedelta(**later)

    def wait(self, **later):
        """A quiet period. The first block after a request starts its clock."""
        self.next_block(seconds=1)
        self.next_block(**later)

    def balance(self, account):
        return Decimal(str(self.currency.balance_of(address=account)))

    def record(self, account=MEMBER):
        return self.validators.get_validator(account=account)

    def fund(self, account, amount):
        self.currency.transfer(amount=amount, to=account, signer="founder")
        self.currency.approve(amount=amount, to="validators", signer=account)

    def register(self, account=MEMBER, fee=FEE):
        self.fund(account, fee)
        return self.call("register", account)

    def delegate(self, amount, validator=MEMBER, delegator="delegator"):
        self.fund(delegator, amount)
        return self.call("delegate", delegator, validator=validator, amount=amount)

    def vote(self, kind, arg):
        """Everybody but the member it is about votes yes until the vote is decided."""
        voters = [member for member in self.validators.get_members() if member != arg]
        proposal = self.call("propose_vote", voters[0], type_of_vote=kind, arg=arg)
        number = self.client.raw_driver.get("validators.total_votes")
        for voter in voters[1:]:
            if proposal["status"] == "pending":
                proposal = self.call("vote", voter, proposal_id=number, vote="yes")
        return proposal

    def exit(self, way, account=MEMBER):
        if way == "removal":
            assert self.vote("remove_member", account)["status"] == "approved"
        elif way == "withdrawal":
            self.call("unregister", account)
        else:
            self.call("announce_leave", account)
            self.wait(days=8)
            self.call("leave", account)

    def unbonds(self, owner=MEMBER):
        return [
            self.validators.get_pending_unbond(unbond_id=unbond_id)
            for unbond_id in self.validators.get_pending_unbond_ids(owner=owner)
        ]

    def check_escrow(self):
        """The contract holds exactly what it owes."""
        state = self.client.raw_driver.items("validators.")
        owed = sum(
            Decimal(str(value))
            for key, value in state.items()
            if key.startswith(
                ("validators.self_bond:", "validators.total_delegated:", "validators.reward_pool:")
            )
        )
        owed += sum(
            Decimal(str(value["amount"]))
            for key, value in state.items()
            if key.startswith("validators.pending_unbonds:") and not value["claimed"]
        )
        assert self.balance("validators") == owed


@pytest.fixture
def chain(tmp_path):
    return Chain(tmp_path)


def test_the_registration_payment_is_self_stake(chain):
    record = chain.register()

    assert record["self_bond"] == record["total_bond"] == FEE
    assert "registration_bond" not in record and "bond" not in record
    chain.check_escrow()


def test_a_registration_and_400000_delegated_are_enough_to_join(chain):
    chain.register()
    chain.delegate(MINIMUM - FEE - 1)
    with pytest.raises(AssertionError, match="minimum total bond"):
        chain.call("propose_vote", FOUNDERS[0], type_of_vote="add_member", arg=MEMBER)

    chain.delegate(1)
    assert chain.vote("add_member", MEMBER)["status"] == "approved"

    assert MEMBER in chain.validators.get_members()
    chain.check_escrow()


@pytest.mark.parametrize("way", ["withdrawal", "removal", "leave"])
def test_nothing_comes_back_before_the_unbonding_period(chain, way):
    chain.register()
    if way != "withdrawal":
        chain.delegate(MINIMUM - FEE)
        chain.vote("add_member", MEMBER)
    chain.exit(way)

    assert chain.balance(MEMBER) == 0
    assert chain.record()["self_bond"] == 0
    [unbond] = chain.unbonds()
    assert (unbond["amount"], unbond["owner"]) == (FEE, MEMBER)
    chain.wait(days=13)
    with pytest.raises(AssertionError, match="still locked"):
        chain.call("claim_unbond", MEMBER, unbond_id=unbond["id"])
    chain.wait(days=1)
    chain.call("claim_unbond", MEMBER, unbond_id=unbond["id"])

    assert chain.balance(MEMBER) == FEE
    with pytest.raises(AssertionError, match="already claimed"):
        chain.call("claim_unbond", MEMBER, unbond_id=unbond["id"])
    chain.check_escrow()


def test_the_registration_payment_pays_penalties(chain):
    chain.register()
    chain.vote("slash_member", {"member": MEMBER, "slash_bps": 500})

    assert chain.record()["self_bond"] == FEE * 95 // 100
    assert chain.balance("dao") == FEE * 5 // 100
    chain.check_escrow()


def test_a_penalty_reaches_the_registration_payment_after_the_exit(chain):
    chain.register()
    chain.exit("withdrawal")
    chain.vote(
        "slash_member", {"member": MEMBER, "slash_bps": 500, "infraction_height": chain.height}
    )
    for _ in range(3):
        chain.next_block(seconds=1)

    assert chain.unbonds()[0]["amount"] == FEE * 95 // 100
    chain.check_escrow()


def test_a_candidate_keeps_its_registration_payment_while_it_holds_a_slot(chain):
    chain.register()
    chain.fund(MEMBER, 50)
    chain.call("bond_self", MEMBER, amount=50)

    with pytest.raises(AssertionError, match="registration"):
        chain.call("unbond_self", MEMBER, amount=51)
    chain.call("unbond_self", MEMBER, amount=50)

    assert chain.record()["self_bond"] == FEE


def test_a_new_registration_pays_again(chain):
    chain.register()
    chain.exit("withdrawal")
    chain.register()

    assert chain.record()["self_bond"] == FEE
    assert [unbond["amount"] for unbond in chain.unbonds()] == [FEE]
    chain.check_escrow()


def test_a_delegator_who_leaves_takes_a_validator_without_margin_out_of_the_set(chain):
    chain.register()
    chain.delegate(MINIMUM - FEE)
    chain.vote("add_member", MEMBER)
    chain.call("undelegate", "delegator", validator=MEMBER, amount=1)

    assert MEMBER not in chain.validators.get_members()
    record = chain.record()
    assert (record["status"], record["self_bond"]) == ("approved", FEE)
    # The own stake is not lost: topped up, the validator can be voted in again.
    chain.fund(MEMBER, 1)
    chain.call("bond_self", MEMBER, amount=1)
    chain.vote("add_member", MEMBER)
    assert MEMBER in chain.validators.get_members()
    chain.check_escrow()


def test_registering_again_as_a_candidate_adds_to_the_stake(chain):
    """After a demotion the account may register again. That must not replace its stake."""
    chain.delegate(1, validator=FOUNDERS[0])
    chain.vote("slash_member", {"member": FOUNDERS[0], "slash_bps": 100})
    chain.register(FOUNDERS[0])

    assert chain.record(FOUNDERS[0])["self_bond"] == MINIMUM * 99 // 100 + FEE
    chain.check_escrow()
