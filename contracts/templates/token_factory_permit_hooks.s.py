def validate_account(account: str):
    require_account(account)
    assert ":" not in account and "." not in account, "Invalid permit spender."
