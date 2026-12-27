"""The foundation of mainnet: three members of con_foundation, two of them decide."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from contracting.local import ContractingClient
from xian_runtime_types.time import Datetime, Timedelta

CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts"
BUNDLE = json.loads((CONTRACTS_DIR / "contracts_mainnet.json").read_text())
PAYEE = "ee" * 32
SPARE = "dd" * 32


def _args(name):
    [args] = [c["constructor_args"] for c in BUNDLE["contracts"] if c["name"] == name]
    return args or {}


MEMBERS = list(_args("con_foundation")["seats"])


class Chain:
    """The contracts around the foundation, deployed with the arguments of mainnet."""

    def __init__(self, path):
        self.now, self.height = Datetime(2027, 1, 1), 1
        self.client = ContractingClient(signer="sys", storage_home=path)
        for name in (
            "time_checkpoints",
            "currency",
            "foundation",
            "con_dao_power",
            "con_dao_factory",
            "con_foundation",
        ):
            self.client.environment = self.environment
            source = (CONTRACTS_DIR / f"{name}.s.py").read_text()
            self.client.submit(source, name=name, constructor_args=_args(name))
        self.keep_time()

    @property
    def environment(self):
        return {"block_num": self.height, "now": self.now}

    def keep_time(self):
        self.call("time_checkpoints", "process_time_anchors", "__time_checkpoints__")

    def wait(self, seconds=1):
        self.height += 1
        self.now = self.now + Timedelta(seconds=seconds)
        self.keep_time()

    def call(self, contract, function, signer="anyone", /, **kwargs):
        proxy = self.client.get_contract_proxy(contract)
        return getattr(proxy, function)(signer=signer, environment=self.environment, **kwargs)

    def balance(self, account):
        return Decimal(str(self.call("currency", "balance_of", address=account)))

    def propose(self, *calls, by=MEMBERS[0]):
        actions = [
            {"contract": contract, "function": function, "kwargs": kwargs}
            for contract, function, kwargs in calls
        ]
        self.wait()
        number = self.call("con_foundation", "propose", by, title="A proposal", calls=actions)
        self.wait()
        return number

    def vote(self, number, *members, choice="for"):
        for member in members:
            self.call("con_foundation", "vote", member, proposal_id=number, choice=choice)
        self.wait()

    def status(self, number):
        return self.call("con_foundation", "get_proposal", proposal_id=number)["status"]

    def execute(self, number):
        self.call("con_foundation", "execute", proposal_id=number)

    def pay(self, amount, to=PAYEE):
        return self.propose(("currency", "transfer", {"amount": amount, "to": to}))


@pytest.fixture
def chain(tmp_path):
    return Chain(tmp_path)


def test_the_foundation_starts_with_a_million_and_owns_the_foundation_contract(chain):
    assert chain.balance("con_foundation") == 1_000_000
    assert chain.call("foundation", "get_pending_owner") is None
    assert chain.client.raw_driver.get("foundation.owner") == "con_foundation"
    dao = chain.call("con_foundation", "get_dao")
    assert (dao["total_power"], dao["guardian"], dao["token"]) == (3, None, None)
    members = chain.call("con_dao_power", "list_members", book="seat-con_foundation")
    assert {member["account"]: member["units"] for member in members["items"]} == dict.fromkeys(
        MEMBERS, 1
    )


def test_two_votes_pay_within_seconds(chain):
    number = chain.pay(1000)
    chain.vote(number, MEMBERS[0])
    assert chain.status(number) == "active"
    with pytest.raises(AssertionError, match="cannot be executed now"):
        chain.execute(number)

    chain.vote(number, MEMBERS[1])
    assert chain.status(number) == "ready"
    chain.execute(number)

    assert chain.balance(PAYEE) == 1000
    assert chain.balance("con_foundation") == 999_000
    with pytest.raises(AssertionError, match="cannot be executed now"):
        chain.execute(number)


@pytest.mark.parametrize("against", [0, 1])
def test_one_vote_never_pays(chain, against):
    number = chain.pay(1000)
    chain.vote(number, MEMBERS[0])
    chain.vote(number, *MEMBERS[1 : 1 + against], choice="against")
    chain.wait(8 * 86400)

    assert chain.status(number) == "defeated"
    with pytest.raises(AssertionError, match="cannot be executed now"):
        chain.execute(number)
    assert chain.balance("con_foundation") == 1_000_000


def test_a_vote_and_an_abstention_pay_only_after_the_whole_week(chain):
    number = chain.pay(1000)
    chain.vote(number, MEMBERS[0])
    chain.vote(number, MEMBERS[1], choice="abstain")
    assert chain.status(number) == "active"
    chain.wait(7 * 86400)
    assert chain.status(number) == "ready"


def test_two_votes_win_against_the_third(chain):
    number = chain.pay(1000)
    chain.vote(number, MEMBERS[2], choice="against")
    chain.vote(number, MEMBERS[0])
    chain.vote(number, MEMBERS[1])

    assert chain.status(number) == "ready"


def test_a_stranger_can_neither_propose_nor_vote(chain):
    with pytest.raises(AssertionError, match="more voting power"):
        chain.propose(("currency", "transfer", {"amount": 1, "to": PAYEE}), by=SPARE)
    number = chain.pay(1)
    with pytest.raises(AssertionError, match="no voting power"):
        chain.vote(number, SPARE)
    with pytest.raises(AssertionError, match="Only an approved proposal"):
        chain.call("con_foundation", "change_rules", MEMBERS[0], settings={})


def test_two_members_replace_the_one_who_lost_the_key(chain):
    lost = MEMBERS[2]
    number = chain.propose(
        ("con_dao_power", "set_seats", {"account": lost, "seats": 0}),
        ("con_dao_power", "set_seats", {"account": SPARE, "seats": 1}),
    )
    chain.vote(number, *MEMBERS[:2])
    chain.execute(number)
    chain.wait()

    number = chain.pay(5)
    with pytest.raises(AssertionError, match="no voting power"):
        chain.vote(number, lost)
    chain.vote(number, MEMBERS[0], SPARE)
    chain.execute(number)
    assert chain.balance(PAYEE) == 5


def test_a_replaced_member_still_votes_on_older_proposals(chain):
    lost = MEMBERS[2]
    older = chain.pay(5)
    number = chain.propose(("con_dao_power", "set_seats", {"account": lost, "seats": 0}))
    chain.vote(number, *MEMBERS[:2])
    chain.execute(number)

    chain.vote(older, MEMBERS[0], lost)
    assert chain.status(older) == "ready"


def test_the_foundation_withdraws_its_fee_share(chain):
    """Fees arrive at the owner itself. This is for XIAN sent to `foundation`."""
    chain.call("currency", "transfer", "con_foundation", amount=40, to="foundation")
    number = chain.propose(("foundation", "withdraw", {"amount": 40}))
    chain.vote(number, *MEMBERS[:2])
    chain.execute(number)

    assert chain.balance("con_foundation") == 1_000_000


def test_the_factory_knows_that_it_did_not_create_the_foundation(chain):
    assert chain.call("con_dao_factory", "get_creation", contract="con_foundation") is None
    assert chain.call("con_dao_factory", "list_daos") == {"count": 0, "items": []}


def test_the_foundation_runs_what_the_factory_deploys(chain):
    chain.call(
        "con_dao_factory",
        "create_dao",
        contract="con_other",
        name="Other",
        settings=_args("con_foundation")["settings"],
        seats={SPARE: 1},
    )
    state = chain.client.raw_driver

    for part in ("__source__", "__xian_ir_v1__"):
        other, foundation = (state.get(f"{name}.{part}") for name in ("con_other", "con_foundation"))
        assert other and other.replace("con_other", "con_foundation") == foundation
