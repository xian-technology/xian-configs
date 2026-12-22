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

def resolve_controller(address: Any):
    if address is None or address == "":
        return ctx.caller
    return address


def build_token_source(enable_permits: bool):
    assert isinstance(enable_permits, bool), "enable_permits must be a boolean."
    if enable_permits:
        return XSC001_TOKEN_SOURCE + XSC002_PERMIT_SOURCE
    return XSC001_TOKEN_SOURCE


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

    if token_logo_url is None:
        token_logo_url = ""
    if token_logo_svg is None:
        token_logo_svg = ""
    if token_website is None:
        token_website = ""

    resolved_initial_holder = resolve_controller(initial_holder)
    resolved_operator = resolve_controller(operator_address)

    submission.submit_contract(
        name=token_contract,
        code=build_token_source(enable_permits),
        owner=None,
        constructor_args={
            "token_name": token_name,
            "token_symbol": token_symbol,
            "token_logo_url": token_logo_url,
            "token_logo_svg": token_logo_svg,
            "token_website": token_website,
            "initial_supply": initial_supply,
            "initial_holder": resolved_initial_holder,
            "operator_address": resolved_operator,
        },
    )
    # The submission makes this factory the token's developer, and the
    # factory cannot spend currency: hand the developer rewards to the caller,
    # as a direct deployment would.
    submission.change_developer(contract=token_contract, new_developer=ctx.caller)

    TokenCreatedEvent(
        {
            "contract": token_contract,
            "creator": ctx.signer,
            "initial_holder": resolved_initial_holder,
            "operator": resolved_operator,
            "token_symbol": token_symbol,
            "initial_supply": initial_supply,
        }
    )

    return {
        "contract": token_contract,
        "creator": ctx.signer,
        "initial_holder": resolved_initial_holder,
        "operator": resolved_operator,
    }
