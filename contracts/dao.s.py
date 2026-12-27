# The network treasury. The validators approve a payout with a `dao_payout` vote.
# It can run seven days later, so that a mistake or stolen keys can be noticed.
CONTROL_CONTRACT = "validators"
PAYOUT_DELAY_DAYS = 7

STATUS_WAITING = "waiting"
STATUS_PAID = "paid"
STATUS_CANCELLED = "cancelled"

proposals = ForeignHash(foreign_contract=CONTROL_CONTRACT, foreign_name="votes")
vote_weights = ForeignHash(
    foreign_contract=CONTROL_CONTRACT, foreign_name="vote_weights"
)

payouts = Hash()
cancel_weights = Hash(default_value=0)
has_cancelled = Hash(default_value=False)

PayoutEvent = LogEvent(
    "TreasuryPayout",
    {
        "proposal_id": {"type": int, "idx": True},
        "status": {"type": str, "idx": True},
        "to": {"type": str, "idx": True},
        "contract_name": str,
        "amount": (int, decimal),
    },
)


def require_waiting(proposal_id: int):
    payout = payouts[proposal_id]
    assert payout is not None and payout["status"] == STATUS_WAITING, (
        "No waiting payout."
    )
    return payout


def store_payout(proposal_id: int, payout: dict, status: str):
    payout["status"] = status
    payouts[proposal_id] = payout
    PayoutEvent(
        {
            "proposal_id": proposal_id,
            "status": status,
            "to": payout["to"],
            "contract_name": payout["contract_name"],
            "amount": payout["amount"],
        }
    )
    return payout


def clock():
    return importlib.import_module("time_checkpoints")


@export
def schedule_payout(proposal_id: int, args: dict):
    assert ctx.caller == CONTROL_CONTRACT, "Only validators can transfer DAO funds."
    payout = {
        "contract_name": args["contract_name"],
        "amount": args["amount"],
        "to": args["to"],
        "approved_height": clock().request_anchor(),
        # The earliest date. After a halt it is later, see payable_at().
        "payable_at": now + datetime.timedelta(days=PAYOUT_DELAY_DAYS),
    }
    return store_payout(proposal_id, payout, STATUS_WAITING)


# The first block after a halt can carry the time from before it. So the wait
# starts with the block after the approval, and is unknown until then.
def payable_at(payout: dict):
    start = clock().get_anchor(height=payout["approved_height"])
    if start is None:
        return None
    return start + datetime.timedelta(days=PAYOUT_DELAY_DAYS)


# Anyone may start a payout that is due. One that fails keeps waiting.
@export
def pay(proposal_id: int):
    payout = require_waiting(proposal_id)
    ready = payable_at(payout)
    assert ready is not None and now >= ready, (
        "A payout runs seven days after its approval."
    )
    store_payout(proposal_id, payout, STATUS_PAID)
    token = importlib.import_module(payout["contract_name"])
    token.transfer(amount=payout["amount"], to=payout["to"])
    return payout


# The voting power of the proposal counts, also of validators removed since. As
# much as could have rejected the vote cancels the payout until it has run.
@export
def cancel_payout(proposal_id: int):
    payout = require_waiting(proposal_id)
    weight = vote_weights[proposal_id, ctx.caller]
    assert weight, "Only validators of the vote can cancel."
    assert not has_cancelled[proposal_id, ctx.caller], "Already cancelled by you."

    has_cancelled[proposal_id, ctx.caller] = True
    cancel_weights[proposal_id] += weight
    proposal = proposals[proposal_id]
    left = proposal["total_weight_snapshot"] - cancel_weights[proposal_id]
    if left < proposal["required_yes_weight"]:
        return store_payout(proposal_id, payout, STATUS_CANCELLED)
    return payout


@export
def get_payout(proposal_id: int):
    payout = payouts[proposal_id]
    if payout is None:
        return None
    return {**payout, "payable_at": payable_at(payout)}
