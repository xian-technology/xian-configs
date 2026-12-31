balances = Hash(default_value=0)
approvals = Hash(default_value=0)
metadata = Hash()
operator = Variable()

TransferEvent = LogEvent(
    "Transfer",
    {
        "from": indexed(str),
        "to": indexed(str),
        "amount": (int, decimal),
    },
)
ApproveEvent = LogEvent(
    "Approve",
    {
        "from": indexed(str),
        "to": indexed(str),
        "amount": (int, decimal),
    },
)


def require_account(account: str):
    key = account.strip() if isinstance(account, str) else ""
    assert key != "", "Account must be non-empty."
    # Only hex-shaped keys need canonical spelling. Other names stay unchanged.
    assert (
        account == key.lower() or len(key) != 64 or key.strip("0123456789abcdefABCDEF")
    ), "Hex account must be a canonical lowercase 64-hex key."


@construct
def seed(
    token_name: str,
    token_symbol: str,
    token_logo_url: str,
    token_logo_svg: str,
    token_website: str,
    initial_supply: Any,
    initial_holder: str,
    operator_address: str,
):
    for text in (token_name, token_symbol, token_logo_url, token_logo_svg, token_website):
        assert isinstance(text, str), "Metadata must be strings."
    # Any balance can hold the entire supply. Use the literal 10**61 bound
    # so the VM does not compute the power on each deployment.
    assert (
        token_name
        and token_symbol
        and isinstance(initial_supply, (int, decimal))
        and 0 <= initial_supply < 10_000_000_000_000_000_000_000_000_000_000_000_000_000_000_000_000_000_000_000_000
    ), "Expected token_name, token_symbol and supply in decimal range."
    require_account(initial_holder)
    # Bootstrap the same checked handoff used after deployment. No external
    # calls occur between these writes. A rejected handoff aborts deployment.
    operator.set(ctx.caller)
    change_operator(operator_address)
    balances[initial_holder] = initial_supply
    metadata["token_name"] = token_name
    metadata["token_symbol"] = token_symbol
    metadata["token_logo_url"] = token_logo_url
    metadata["token_logo_svg"] = token_logo_svg
    metadata["token_website"] = token_website
    metadata["total_supply"] = initial_supply


@export
def change_metadata(key: str, value: Any):
    assert ctx.caller == operator.get(), "Only operator can set metadata!"
    # Same rule as currency: the operator lives in `operator`, the supply is fixed.
    assert key in (
        "token_name",
        "token_symbol",
        "token_logo_url",
        "token_logo_svg",
        "token_website",
    ), "Only display metadata can be changed."
    metadata[key] = value


@export
def change_operator(new_operator: str):
    assert ctx.caller == operator.get(), "Only operator can change operator!"
    # Match the VM contract-name alphabet or a 64-hex key. Stripping the
    # allowed characters leaves an empty string only if every character matches.
    assert (
        isinstance(new_operator, str)
        and new_operator
        and len(new_operator) <= 64
        and (
            (
                new_operator[0] in "abcdefghijklmnopqrstuvwxyz"
                and not new_operator.strip("abcdefghijklmnopqrstuvwxyz0123456789_")
            )
            or (len(new_operator) == 64 and not new_operator.strip("0123456789abcdef"))
        )
    ), "Invalid operator. Use a canonical lowercase key or contract name."
    operator.set(new_operator)


@export
def balance_of(address: str):
    return balances[address]


@export
def transfer(amount: decimal, to: str):
    require_account(to)
    assert amount > 0, "Cannot send negative balances!"
    assert balances[ctx.caller] >= amount, "Not enough coins to send!"
    balances[ctx.caller] -= amount
    balances[to] += amount
    TransferEvent({"from": ctx.caller, "to": to, "amount": amount})


@export
def approve(amount: decimal, to: str):
    require_account(to)
    assert amount >= 0, "Cannot approve negative balances!"
    approvals[ctx.caller, to] = amount
    ApproveEvent({"from": ctx.caller, "to": to, "amount": amount})


@export
def transfer_from(amount: decimal, to: str, main_account: str):
    require_account(to)
    assert amount > 0, "Cannot send negative balances!"
    assert approvals[main_account, ctx.caller] >= amount, (
        "Not enough coins approved to send!"
    )
    assert balances[main_account] >= amount, "Not enough coins to send!"
    approvals[main_account, ctx.caller] -= amount
    balances[main_account] -= amount
    balances[to] += amount
    TransferEvent({"from": main_account, "to": to, "amount": amount})
