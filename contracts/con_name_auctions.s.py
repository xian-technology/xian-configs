import con_nameservice
import currency
import time_checkpoints

MAX_DAYS = 14
# A buyer needs time to renew a name that is not bought forever.
DAYS_LEFT_AFTER = 30
# A bid shortly before the end leaves others this time to answer.
MINUTES_TO_ANSWER = 10

permanent_names = ForeignHash(foreign_contract="con_nameservice", foreign_name="permanent")

# One auction per name. The contract owns the name and holds the highest bid.
auctions = Hash(default_value=None)

AuctionStartedEvent = LogEvent(
    "AuctionStarted",
    {"name": indexed(str), "seller": indexed(str), "price": int, "days": int},
)
BidPlacedEvent = LogEvent(
    "BidPlaced",
    {"name": indexed(str), "bidder": indexed(str), "amount": int},
)
NameSoldEvent = LogEvent(
    "NameSold",
    {"name": indexed(str), "seller": indexed(str), "buyer": indexed(str), "price": int},
)
# Without a sale: stopped, no bid, or the name expired before anybody finished it.
AuctionEndedEvent = LogEvent(
    "AuctionEnded",
    {"name": indexed(str), "seller": indexed(str)},
)


def require_auction(key: str):
    auction = auctions[key]
    assert auction is not None, "There is no auction for this name."
    return auction


# None as long as the clock of the start or of the latest bid is unknown. After a
# halt the first block can still carry the old time, so both count from the block
# after them.
def end_of(auction: dict):
    started = time_checkpoints.get_anchor(height=auction["height"])
    if started is None:
        return None
    end = started + datetime.timedelta(days=auction["days"])
    if auction["bidder"] is None:
        return end
    answered = time_checkpoints.get_anchor(height=auction["bid_height"])
    if answered is None:
        return None
    answer_until = answered + datetime.timedelta(minutes=MINUTES_TO_ANSWER)
    if answer_until > end:
        return answer_until
    return end


def holds(key: str):
    return con_nameservice.owner_of(name=key) == ctx.this


def has_ended(key: str, end):
    # A halt can outlast the lease before the start or bid clock even begins.
    return (end is not None and now >= end) or not holds(key)


# At least a twentieth more than the bid before, rounded up.
def minimum_bid(auction: dict):
    if auction["bidder"] is None:
        return auction["price"]
    return auction["amount"] + (auction["amount"] + 19) // 20


def pay_back(auction: dict):
    if auction["bidder"] is not None:
        currency.transfer(amount=auction["amount"], to=auction["bidder"])


# If the name expired before anybody finished the auction, only the money goes back.
def end_unsold(key: str, auction: dict):
    auctions[key] = None
    pay_back(auction)
    if holds(key):
        con_nameservice.transfer(name=key, to=auction["seller"])
    AuctionEndedEvent({"name": key, "seller": auction["seller"]})


def require_time_left(key: str, days: int):
    if permanent_names[key]:
        return
    expires = con_nameservice.expiry_of(name=key)
    assert expires is not None, "This name starts with the next block. Try again then."
    assert expires >= now + datetime.timedelta(days=days + DAYS_LEFT_AFTER), (
        "Renew this name first. It must be valid for 30 days after the auction."
    )


@export
def start_auction(name: str, price: int, days: int):
    """Sell a name to the highest bidder. Approve the name for this contract first."""
    key = name.lower()
    assert 0 < price < 10**60, "The price must be above 0."
    assert 0 < days <= MAX_DAYS, "An auction takes 1 to 14 days."
    assert con_nameservice.owner_of(name=key) == ctx.caller, "You do not own this name."
    if auctions[key] is not None:
        end_unsold(key, auctions[key])
    require_time_left(key, days)
    con_nameservice.transfer_from(name=key, to=ctx.this, main_account=ctx.caller)
    auctions[key] = {
        "seller": ctx.caller,
        "price": price,
        "days": days,
        "height": time_checkpoints.request_anchor(),
        "bidder": None,
        "amount": 0,
        "bid_height": None,
    }
    AuctionStartedEvent({"name": key, "seller": ctx.caller, "price": price, "days": days})


@export
def bid(name: str, amount: int):
    """Bid whole XIAN. Approve the amount first. Whoever is outbid gets it back at once."""
    key = name.lower()
    auction = require_auction(key)
    assert ctx.caller != auction["seller"], "You cannot bid for your own name."
    assert not has_ended(key, end_of(auction)), "This auction has ended."
    lowest = minimum_bid(auction)
    assert amount >= lowest, f"Bid at least {lowest} XIAN."
    currency.transfer_from(amount=amount, to=ctx.this, main_account=ctx.caller)
    pay_back(auction)
    auction["bidder"] = ctx.caller
    auction["amount"] = amount
    auction["bid_height"] = time_checkpoints.request_anchor()
    auctions[key] = auction
    BidPlacedEvent({"name": key, "bidder": ctx.caller, "amount": amount})


@export
def settle(name: str):
    """Hand over the name and the money after the end. Everybody can do it."""
    key = name.lower()
    auction = require_auction(key)
    assert has_ended(key, end_of(auction)), "This auction is still running."
    if auction["bidder"] is None or not holds(key):
        end_unsold(key, auction)
        return
    auctions[key] = None
    con_nameservice.transfer(name=key, to=auction["bidder"])
    currency.transfer(amount=auction["amount"], to=auction["seller"])
    NameSoldEvent({
        "name": key,
        "seller": auction["seller"],
        "buyer": auction["bidder"],
        "price": auction["amount"],
    })


@export
def cancel(name: str):
    """Stop an auction that has no bid yet."""
    key = name.lower()
    auction = require_auction(key)
    assert ctx.caller == auction["seller"], "Only the seller can stop this auction."
    assert auction["bidder"] is None, "This auction has a bid and must go on."
    end_unsold(key, auction)


@export
def get_auction(name: str):
    """The running or unfinished auction of a name, or None."""
    key = name.lower()
    auction = auctions[key]
    if auction is None:
        return None
    end = end_of(auction)
    return {
        "seller": auction["seller"],
        "price": auction["price"],
        "bidder": auction["bidder"],
        "amount": auction["amount"],
        "minimum_bid": minimum_bid(auction),
        "ends_at": end,
        "ended": has_ended(key, end),
    }
