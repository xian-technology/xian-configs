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

# GENERATED TOKEN FACTORY ARTIFACTS START
# Source of truth: contracts/templates/ and contracts/currency.s.py. Regenerate via `uv run --project ../xian-cli python ./scripts/generate_token_factory_artifacts.py --write`.
XSC001_TOKEN_SOURCE = (
    'balances = Hash(default_value=0)\napprovals = Hash(default_value=0)\nmetadata = Hash()\nope'
    "rator = Variable()\nTransferEvent = LogEvent('Transfer', {'from': indexed(str), 'to': ind"
    "exed(str), 'amount': (int, decimal)})\nApproveEvent = LogEvent('Approve', {'from': indexe"
    "d(str), 'to': indexed(str), 'amount': (int, decimal)})\n\ndef require_account(account: str"
    "):\n    key = account.strip() if isinstance(account, str) else ''\n    assert key != '', '"
    "Account must be non-empty.'\n    assert account == key.lower() or len(key) != 64 or key.s"
    "trip('0123456789abcdefABCDEF'), 'Hex account must be a canonical lowercase 64-hex key.'\n"
    '\n@construct\ndef seed(token_name: str, token_symbol: str, token_logo_url: str, token_logo'
    '_svg: str, token_website: str, initial_supply: Any, initial_holder: str, operator_addres'
    's: str):\n    for text in (token_name, token_symbol, token_logo_url, token_logo_svg, toke'
    "n_website):\n        assert isinstance(text, str), 'Metadata must be strings.'\n    assert"
    ' token_name and token_symbol and isinstance(initial_supply, (int, decimal)) and (0 <= in'
    "itial_supply < 10000000000000000000000000000000000000000000000000000000000000), 'Expecte"
    "d token_name, token_symbol and supply in decimal range.'\n    require_account(initial_hol"
    'der)\n    operator.set(ctx.caller)\n    change_operator(operator_address)\n    balances[ini'
    "tial_holder] = initial_supply\n    metadata['token_name'] = token_name\n    metadata['toke"
    "n_symbol'] = token_symbol\n    metadata['token_logo_url'] = token_logo_url\n    metadata['"
    "token_logo_svg'] = token_logo_svg\n    metadata['token_website'] = token_website\n    meta"
    "data['total_supply'] = initial_supply\n\n@export\ndef change_metadata(key: str, value: Any)"
    ":\n    assert ctx.caller == operator.get(), 'Only operator can set metadata!'\n    assert "
    "key in ('token_name', 'token_symbol', 'token_logo_url', 'token_logo_svg', 'token_website"
    "'), 'Only display metadata can be changed.'\n    metadata[key] = value\n\n@export\ndef chang"
    "e_operator(new_operator: str):\n    assert ctx.caller == operator.get(), 'Only operator c"
    "an change operator!'\n    assert isinstance(new_operator, str) and new_operator and (len("
    "new_operator) <= 64) and (new_operator[0] in 'abcdefghijklmnopqrstuvwxyz' and (not new_o"
    "perator.strip('abcdefghijklmnopqrstuvwxyz0123456789_')) or (len(new_operator) == 64 and "
    "(not new_operator.strip('0123456789abcdef')))), 'Invalid operator. Use a canonical lower"
    "case key or contract name.'\n    operator.set(new_operator)\n\n@export\ndef balance_of(addre"
    'ss: str):\n    return balances[address]\n\n@export\ndef transfer(amount: decimal, to: str):\n'
    "    require_account(to)\n    assert amount > 0, 'Cannot send negative balances!'\n    asse"
    "rt balances[ctx.caller] >= amount, 'Not enough coins to send!'\n    balances[ctx.caller] "
    "-= amount\n    balances[to] += amount\n    TransferEvent({'from': ctx.caller, 'to': to, 'a"
    "mount': amount})\n\n@export\ndef approve(amount: decimal, to: str):\n    require_account(to)"
    "\n    assert amount >= 0, 'Cannot approve negative balances!'\n    approvals[ctx.caller, t"
    "o] = amount\n    ApproveEvent({'from': ctx.caller, 'to': to, 'amount': amount})\n\n@export\n"
    'def transfer_from(amount: decimal, to: str, main_account: str):\n    require_account(to)\n'
    "    assert amount > 0, 'Cannot send negative balances!'\n    assert approvals[main_accoun"
    "t, ctx.caller] >= amount, 'Not enough coins approved to send!'\n    assert balances[main_"
    "account] >= amount, 'Not enough coins to send!'\n    approvals[main_account, ctx.caller] "
    '-= amount\n    balances[main_account] -= amount\n    balances[to] += amount\n    TransferEv'
    "ent({'from': main_account, 'to': to, 'amount': amount})"
)
XSC002_PERMIT_SOURCE = (
    "\n\ndef validate_account(account: str):\n    require_account(account)\n    assert ':' not in"
    " account and '.' not in account, 'Invalid permit spender.'\npermit_nonces = Hash(default_"
    'value=0)\n\ndef set_allowance(owner: str, spender: str, amount: decimal):\n    assert amoun'
    "t >= 0, 'Cannot approve negative balances.'\n    approvals[owner, spender] = amount\n    A"
    "pproveEvent({'from': owner, 'to': spender, 'amount': amount})\n\n@export\ndef permit(owner:"
    ' str, spender: str, amount: Any, deadline: str, nonce: int, signature: str, context: str'
    "=''):\n    assert not isinstance(amount, bool), 'Invalid permit amount.'\n    value = deci"
    "mal(str(amount))\n    validate_account(spender)\n    if context != '':\n        assert ctx."
    "caller == spender, 'Only the spender can redeem a contextual permit.'\n    assert isinsta"
    "nce(nonce, int) and (not isinstance(nonce, bool)) and (nonce >= 0), 'Invalid permit nonc"
    "e.'\n    assert nonce == permit_nonces[owner], 'Invalid permit nonce.'\n    expiry = datet"
    "ime.datetime.strptime(deadline, '%Y-%m-%d %H:%M:%S')\n    assert now < expiry, 'Permit ha"
    "s expired.'\n    assert deadline == str(expiry), 'Noncanonical permit deadline.'\n    fiel"
    'ds = [chain_id, ctx.this, owner, spender, str(value), deadline, str(nonce), context]\n   '
    " message = 'xian-permit-v3:' + ':'.join([hashlib.sha3_text('s:' + field) for field in fi"
    "elds])\n    assert crypto.verify_account(owner, message, signature), 'Invalid account per"
    "mit.'\n    permit_nonces[owner] = nonce + 1\n    set_allowance(owner, spender, value)"
)
# GENERATED TOKEN FACTORY ARTIFACTS END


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
