import submission

TokenCreatedEvent = LogEvent(
    "TokenCreated",
    {
        "contract": indexed(str),
        "creator": indexed(str),
        "operator": indexed(str),
        "initial_holder": str,
        "token_symbol": str,
        "initial_supply": (int, decimal),
    },
)

{{ GENERATED_TOKEN_ARTIFACTS }}


@export
def create_token(
    token_contract: str,
    token_name: str,
    token_symbol: str,
    initial_supply: Any,
    token_logo_url: str = "",
    token_logo_svg: str = "",
    token_website: str = "",
    initial_holder: str = None,
    operator_address: str = None,
    enable_permits: bool = False,
):
    assert isinstance(token_contract, str) and token_contract != "", "token_contract must be non-empty."

    if initial_holder in (None, ""):
        initial_holder = ctx.caller
    if operator_address in (None, ""):
        operator_address = ctx.caller

    assert isinstance(enable_permits, bool), "enable_permits must be a boolean."
    source = (
        XSC001_TOKEN_SOURCE + XSC002_PERMIT_SOURCE
        if enable_permits
        else XSC001_TOKEN_SOURCE
    )

    submission.submit_contract(
        name=token_contract,
        code=source,
        owner=None,
        constructor_args={
            "token_name": token_name,
            "token_symbol": token_symbol,
            "token_logo_url": "" if token_logo_url is None else token_logo_url,
            "token_logo_svg": "" if token_logo_svg is None else token_logo_svg,
            "token_website": "" if token_website is None else token_website,
            "initial_supply": initial_supply,
            "initial_holder": initial_holder,
            "operator_address": operator_address,
        },
    )
    # The submission makes this factory the token's developer, and the
    # factory cannot spend currency: hand the developer rewards to the caller,
    # as a direct deployment would.
    submission.change_developer(contract=token_contract, new_developer=ctx.caller)

    result = {
        "contract": token_contract,
        "creator": ctx.signer,
        "initial_holder": initial_holder,
        "operator": operator_address,
    }
    TokenCreatedEvent(
        {**result, "token_symbol": token_symbol, "initial_supply": initial_supply}
    )
    return result
