balances = Hash(default_value=0)
approvals = Hash(default_value=0)
permit_nonces = Hash(default_value=0)
metadata = Hash()

GOVERNANCE_CONTRACT = "governance"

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


def canonical_genesis_amount(value: Any):
    assert not isinstance(value, bool), "Genesis balance must not be boolean."
    amount = decimal(str(value))
    assert amount >= 0, "Genesis balance cannot be negative."
    return amount


def require_genesis_account(account: str):
    assert isinstance(account, str) and account != "", (
        "Genesis account must be non-empty."
    )
    return validate_account(account)


def require_canonical_hex_account(account: str):
    key = account.strip()
    if len(key) != 64 or account == key.lower():
        return
    for character in key:
        if character not in "0123456789abcdefABCDEF":
            return
    assert False, "Hex account must be a canonical lowercase 64-hex key."


@export
def validate_account(account: str):
    assert isinstance(account, str) and account != "", "Account must be non-empty."
    assert ":" not in account and "." not in account, (
        "Account contains a reserved storage separator."
    )
    assert len(account.encode("utf-8")) <= 511 - len("currency.balances:"), (
        "Account exceeds the storage key limit."
    )
    require_canonical_hex_account(account)
    return account


def seed_default_balances(vk: str):
    founder = validate_account(vk)
    founder_allocation = 11111111.1  # 5% team and 5% seed participation
    team_allocation = 66666666.6  # 15% team and 45% public tokens
    dao_allocation = 33333333.3
    balances["team_lock"] = team_allocation
    balances["dao"] = dao_allocation
    balances[founder] += founder_allocation
    return founder_allocation + team_allocation + dao_allocation


def seed_configured_balances(initial_balances: dict):
    assert initial_balances is not None, "initial_balances is required."
    assert len(initial_balances) > 0, "initial_balances must not be empty."

    total_supply = decimal("0")
    for account in initial_balances:
        account = require_genesis_account(account)
        amount = canonical_genesis_amount(initial_balances[account])
        balances[account] = amount
        total_supply += amount

    assert total_supply > 0, "Genesis total supply must be positive."
    return total_supply


def seed_token_metadata(token_metadata: dict = None):
    metadata["token_name"] = "XIAN"
    metadata["token_symbol"] = "XIAN"
    metadata["token_logo_url"] = "https://xian.org/assets/img/logo.svg"
    metadata["token_logo_svg"] = ""
    metadata["token_website"] = "https://xian.org"
    metadata["operator"] = "team_lock"

    if token_metadata is None:
        return

    for key in token_metadata:
        assert key != "total_supply", "total_supply is managed by the contract."
        assert key != "operator", "operator is managed by governance."
        metadata[key] = token_metadata[key]


@construct
def seed(
    vk: str,
    initial_balances: dict = None,
    token_metadata: dict = None,
):
    if initial_balances is None:
        total_supply = seed_default_balances(vk)
    else:
        total_supply = seed_configured_balances(initial_balances)

    seed_token_metadata(token_metadata)
    metadata["total_supply"] = total_supply


@export
def change_metadata(key: str, value: Any):
    assert ctx.caller == metadata["operator"], "Only operator can set metadata."
    assert key != "total_supply", "total_supply is managed by the contract."
    assert key != "operator", "operator is managed by governance."
    metadata[key] = value


def require_governance():
    assert ctx.caller == GOVERNANCE_CONTRACT, (
        "Only governance can change sensitive currency settings."
    )


def require_name(name: str, label: str):
    assert isinstance(name, str) and name != "", label + " must be non-empty."
    return name


@export
def set_operator(new_operator: str):
    require_governance()
    metadata["operator"] = require_name(new_operator, "new_operator")
    return metadata["operator"]


@export
def transfer(amount: decimal, to: str):
    assert amount > 0, "Cannot send negative balances."
    validate_account(to)
    assert balances[ctx.caller] >= amount, "Not enough coins to send."

    balances[ctx.caller] -= amount
    balances[to] += amount

    TransferEvent({"from": ctx.caller, "to": to, "amount": amount})


def set_allowance(owner: str, spender: str, amount: decimal):
    assert amount >= 0, "Cannot approve negative balances."
    approvals[owner, spender] = amount
    ApproveEvent({"from": owner, "to": spender, "amount": amount})


@export
def approve(amount: decimal, to: str):
    set_allowance(ctx.caller, to, amount)


@export
def permit(owner: str, spender: str, amount: Any, deadline: str, nonce: int,
           signature: str, context: str = ""):
    assert not isinstance(amount, bool), "Invalid permit amount."
    value = decimal(str(amount))
    validate_account(spender)
    if context != "":
        assert ctx.caller == spender, "Only the spender can redeem a contextual permit."
    assert isinstance(nonce, int) and not isinstance(nonce, bool) and nonce >= 0, "Invalid permit nonce."
    assert nonce == permit_nonces[owner], "Invalid permit nonce."
    expiry = datetime.datetime.strptime(deadline, "%Y-%m-%d %H:%M:%S")
    assert now < expiry, "Permit has expired."
    assert deadline == str(expiry), "Noncanonical permit deadline."
    fields = [chain_id, ctx.this, owner, spender, str(value), deadline, str(nonce), context]
    message = "xian-permit-v3:" + ":".join([hashlib.sha3_text("s:" + field) for field in fields])
    assert crypto.verify_account(owner, message, signature), "Invalid account permit."
    permit_nonces[owner] = nonce + 1
    set_allowance(owner, spender, value)


@export
def transfer_from(amount: decimal, to: str, main_account: str):
    assert amount > 0, "Cannot send negative balances."
    validate_account(to)
    assert approvals[main_account, ctx.caller] >= amount, (
        f"Not enough coins approved to send. You have {approvals[main_account, ctx.caller]} approved and are trying to spend {amount}"
    )
    assert balances[main_account] >= amount, "Not enough coins to send."

    approvals[main_account, ctx.caller] -= amount
    balances[main_account] -= amount
    balances[to] += amount

    TransferEvent({"from": main_account, "to": to, "amount": amount})


@export
def balance_of(address: str):
    return balances[address]
