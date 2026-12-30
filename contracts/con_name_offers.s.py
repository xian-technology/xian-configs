import con_nameservice
import currency

# A buyer needs time to renew a name that is not bought forever.
DAYS_LEFT = 30

permanent_names = ForeignHash(foreign_contract="con_nameservice", foreign_name="permanent")

# What an account pays for a name, by name and account. The contract holds the money.
offers = Hash(default_value=None)

OfferMadeEvent = LogEvent(
    "OfferMade",
    {"name": indexed(str), "buyer": indexed(str), "amount": int},
)
OfferWithdrawnEvent = LogEvent(
    "OfferWithdrawn",
    {"name": indexed(str), "buyer": indexed(str)},
)
NameSoldEvent = LogEvent(
    "NameSold",
    {"name": indexed(str), "seller": indexed(str), "buyer": indexed(str), "price": int},
)


def pay_back(key: str, buyer: str):
    amount = offers[key, buyer]
    if amount is not None:
        offers[key, buyer] = None
        currency.transfer(amount=amount, to=buyer)


def require_time_left(key: str):
    if permanent_names[key]:
        return
    expires = con_nameservice.expiry_of(name=key)
    assert expires is not None, "This name starts with the next block. Try again then."
    assert expires >= now + datetime.timedelta(days=DAYS_LEFT), (
        "Renew this name first. It must be valid for 30 more days."
    )


@export
def make_offer(name: str, amount: int):
    """Offer whole XIAN for a name of somebody else. Approve the amount first.

    A new offer replaces the one before, whose money comes back."""
    key = name.lower()
    assert 0 < amount < 10**60, "Offer more than 0."
    owner = con_nameservice.owner_of(name=key)
    assert owner is not None, "Nobody has this name. Register it instead."
    assert owner != ctx.caller, "This is your own name."
    pay_back(key, ctx.caller)
    currency.transfer_from(amount=amount, to=ctx.this, main_account=ctx.caller)
    offers[key, ctx.caller] = amount
    OfferMadeEvent({"name": key, "buyer": ctx.caller, "amount": amount})


@export
def withdraw(name: str):
    """Take an offer back, with its money. This is possible at any time."""
    key = name.lower()
    assert offers[key, ctx.caller] is not None, "You have no offer for this name."
    pay_back(key, ctx.caller)
    OfferWithdrawnEvent({"name": key, "buyer": ctx.caller})


# The amount is what the owner saw: the buyer can change the offer until then.
@export
def accept(name: str, buyer: str, amount: int):
    """Sell a name for the money of an offer. Approve the name for this contract first."""
    key = name.lower()
    assert con_nameservice.owner_of(name=key) == ctx.caller, "You do not own this name."
    assert buyer != ctx.caller, "This is your own offer. Take it back instead."
    assert offers[key, buyer] == amount, "This offer is gone or has changed."
    require_time_left(key)
    offers[key, buyer] = None
    con_nameservice.transfer_from(name=key, to=ctx.this, main_account=ctx.caller)
    con_nameservice.transfer(name=key, to=buyer)
    currency.transfer(amount=amount, to=ctx.caller)
    NameSoldEvent({"name": key, "seller": ctx.caller, "buyer": buyer, "price": amount})
