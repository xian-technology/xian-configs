# Scripts

## Purpose
Helpers that generate and validate the committed network assets.

## Contents

- `validate-manifests.py` checks canonical network manifests,
  generated system assets, and contract bundles.
- `sync-product-contracts.py` copies the nameservice, DEX and DAO contracts
  from the sibling checkouts `xian-contracts`, `xian-dex` and `xian-dao` and
  updates their pins in `contracts/product_contracts.json`. `--check` only
  reports outdated copies.
- `generate_token_factory_artifacts.py --write` builds `token_factory.s.py` from the
  [templates](../contracts/templates/README.md). `--check` only verifies it.
- `sync-mainnet-allocations.py` copies the accepted mainnet allocation source
  from `contracts/mainnet_allocations.json` into the mainnet contract bundle.
  `mainnet_allocations.py` parses that file for both scripts and refuses any
  entry that would not reach genesis exactly as written.

## Notes

- Scripts here validate committed assets. They should not grow into a second runtime.
