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
    "):\n    assert account != '', 'Account must be non-empty.'\n    key = account.strip()\n    "
    'if len(key) != 64 or account == key.lower():\n        return\n    for character in key:\n  '
    "      if character not in '0123456789abcdefABCDEF':\n            return\n    assert False,"
    " 'Hex account must be a canonical lowercase 64-hex key.'\n\n@construct\ndef seed(token_name"
    ': str, token_symbol: str, token_logo_url: str, token_logo_svg: str, token_website: str, '
    'initial_supply: Any, initial_holder: str, operator_address: str):\n    assert isinstance('
    "token_name, str) and token_name != '', 'token_name must be non-empty.'\n    assert isinst"
    "ance(token_symbol, str) and token_symbol != '', 'token_symbol must be non-empty.'\n    as"
    "sert isinstance(token_logo_url, str), 'token_logo_url must be a string.'\n    assert isin"
    "stance(token_logo_svg, str), 'token_logo_svg must be a string.'\n    assert isinstance(to"
    "ken_website, str), 'token_website must be a string.'\n    assert isinstance(initial_suppl"
    "y, (int, decimal)), 'initial_supply must be numeric.'\n    assert initial_supply >= 0, 'i"
    "nitial_supply must be non-negative.'\n    assert initial_supply < 10 ** 61, 'initial_supp"
    "ly exceeds the decimal range.'\n    assert isinstance(initial_holder, str) and initial_ho"
    "lder != '', 'initial_holder must be non-empty.'\n    assert isinstance(operator_address, "
    "str) and operator_address != '', 'operator_address must be non-empty.'\n    require_accou"
    'nt(initial_holder)\n    require_account(operator_address)\n    balances[initial_holder] = '
    "initial_supply\n    metadata['token_name'] = token_name\n    metadata['token_symbol'] = to"
    "ken_symbol\n    metadata['token_logo_url'] = token_logo_url\n    metadata['token_logo_svg'"
    "] = token_logo_svg\n    metadata['token_website'] = token_website\n    metadata['total_sup"
    "ply'] = initial_supply\n    operator.set(operator_address)\n\n@export\ndef change_metadata(k"
    "ey: str, value: Any):\n    assert ctx.caller == operator.get(), 'Only operator can set me"
    "tadata!'\n    assert key in ('token_name', 'token_symbol', 'token_logo_url', 'token_logo_"
    "svg', 'token_website'), 'Only display metadata can be changed.'\n    metadata[key] = valu"
    'e\n\n@export\ndef change_operator(new_operator: str):\n    assert ctx.caller == operator.get'
    "(), 'Only operator can change operator!'\n    assert isinstance(new_operator, str) and ne"
    "w_operator != '', 'new_operator must be non-empty.'\n    require_account(new_operator)\n  "
    '  operator.set(new_operator)\n\n@export\ndef operator_of():\n    return operator.get()\n\n@exp'
    'ort\ndef balance_of(address: str):\n    return balances[address]\n\n@export\ndef transfer(amo'
    "unt: decimal, to: str):\n    require_account(to)\n    assert amount > 0, 'Cannot send nega"
    "tive balances!'\n    assert balances[ctx.caller] >= amount, 'Not enough coins to send!'\n "
    "   balances[ctx.caller] -= amount\n    balances[to] += amount\n    TransferEvent({'from': "
    "ctx.caller, 'to': to, 'amount': amount})\n\n@export\ndef approve(amount: decimal, to: str):"
    "\n    require_account(to)\n    assert amount >= 0, 'Cannot approve negative balances!'\n   "
    " approvals[ctx.caller, to] = amount\n    ApproveEvent({'from': ctx.caller, 'to': to, 'amo"
    "unt': amount})\n\n@export\ndef transfer_from(amount: decimal, to: str, main_account: str):\n"
    "    require_account(to)\n    assert amount > 0, 'Cannot send negative balances!'\n    asse"
    "rt approvals[main_account, ctx.caller] >= amount, f'Not enough coins approved to send! Y"
    "ou have {approvals[main_account, ctx.caller]} and are trying to spend {amount}'\n    asse"
    "rt balances[main_account] >= amount, 'Not enough coins to send!'\n    approvals[main_acco"
    'unt, ctx.caller] -= amount\n    balances[main_account] -= amount\n    balances[to] += amou'
    "nt\n    TransferEvent({'from': main_account, 'to': to, 'amount': amount})"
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

def resolve_controller(address: Any, field_name: str):
    if address is None or address == "":
        return ctx.caller

    assert isinstance(address, str), field_name + " must be a string."
    assert address != "", field_name + " must be non-empty."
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
    assert isinstance(token_name, str) and token_name != "", "token_name must be non-empty."
    assert isinstance(token_symbol, str) and token_symbol != "", "token_symbol must be non-empty."
    assert isinstance(initial_supply, (int, decimal)), "initial_supply must be numeric."
    assert initial_supply >= 0, "initial_supply must be non-negative."

    if token_logo_url is None:
        token_logo_url = ""
    if token_logo_svg is None:
        token_logo_svg = ""
    if token_website is None:
        token_website = ""

    assert isinstance(token_logo_url, str), "token_logo_url must be a string."
    assert isinstance(token_logo_svg, str), "token_logo_svg must be a string."
    assert isinstance(token_website, str), "token_website must be a string."

    resolved_initial_holder = resolve_controller(
        initial_holder, "initial_holder"
    )
    resolved_operator = resolve_controller(
        operator_address, "operator_address"
    )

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
