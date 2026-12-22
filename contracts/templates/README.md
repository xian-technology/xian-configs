# Token Factory Templates

`token_factory_xsc001_token_template.s.py` owns the source of tokens created by
the factory. `token_factory_contract_template.s.py` owns the factory wrapper.
The generator embeds the canonical child source into `../token_factory.s.py`;
edit these inputs and regenerate the contract.

`create_token(..., enable_permits=True)` appends the optional XSC002
extension at deployment. The generator compiles both variants, verifies
that the standard source is an exact prefix, then embeds only the extra
source alongside the base token. The default is `False`.

The generator takes `permit_nonces`, `set_allowance` and `permit` from
`../currency.s.py`. `token_factory_permit_hooks.s.py` adapts spender
validation to the child token. Changes to any of those inputs require
regeneration. Each child runs the code locally, so the factory never holds
allowances or verifies signatures for a deployed token.

Read the current operator from the `<token>.operator` state key.
Only that account can transfer this role with `change_operator(new_operator)`.
The factory uses the immediate caller for an omitted, null or empty operator
or initial holder. An explicit null logo or website becomes an empty string.
The child validates constructor inputs so the same rules apply to direct
deployments. Both the constructor and `change_operator` accept a lowercase
64-hex key or a VM contract name. Names start with a lowercase ASCII letter
and contain at most 64 lowercase ASCII letters, digits or underscores.
The token checks spelling only. It does not check whether the operator
exists or can call the token.
`change_metadata` accepts the same keys as `currency.change_metadata`: name,
symbol, logo URL, logo SVG and website. It refuses `operator`,
`total_supply` and any other key, so `metadata` never names a different
operator.

Hex public-key initial holders, operators, transfer recipients and approval
targets must use lowercase spelling without surrounding whitespace. A mixed-case hex key cannot
sign transactions as that account. Named contract targets retain their exact
spelling. The contract rejects invalid spellings rather than rewriting signed
arguments.

Regenerate and verify from the repository root:

```bash
uv run --project ../xian-cli python scripts/generate_token_factory_artifacts.py --write
uv run --project ../xian-cli python scripts/generate_token_factory_artifacts.py --check
uv run --project ../xian-cli --group dev python -m pytest -q tests/test_token_factory_canonical_accounts.py
```
