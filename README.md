# xian-configs

[![CI](https://github.com/xian-technology/xian-configs/actions/workflows/validate.yml/badge.svg)](https://github.com/xian-technology/xian-configs/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

`xian-configs` holds the definitions of the Xian networks: one manifest per
network, and the contracts and allocations that make up its genesis. The CLI, the
stack and the deployment tools build a reproducible genesis from these files.

The repo contains data. Node behavior, image builds and operator commands live in
the repos that read it.

## Overview

```mermaid
flowchart LR
  Manifest["networks/&lt;name&gt;/manifest.json"] --> CLI["xian-cli resolves and validates"]
  Bundle["contracts/contracts_&lt;bundle&gt;.json and sources"] --> CLI
  CLI --> Runtime["xian-stack or xian-deploy runs the node"]
  Runtime --> Chain["Configured Xian chain"]
  Chain --> Apps["Wallets, sites and SDK apps"]
```

| Asset | Location | What it answers |
| --- | --- | --- |
| Network manifest | `networks/<name>/manifest.json` | which chain, its chain ID, fee policy, genesis bundle and release inputs |
| Contract bundle | `contracts/contracts_<bundle>.json` | which contracts are in genesis, in which order and with which arguments |
| Contract sources | `contracts/*.s.py` | the code of the genesis contracts |
| Mainnet allocations | `contracts/mainnet_allocations.json` | the XIAN balances of mainnet's genesis |

Genesis is rendered from the bundle; no genesis file is stored here.

There are two networks and three bundles:

- **`local`** (`xian-local-1`) serves the single-node dev node and localnets. The
  `local-matrict` bundle adds the experimental native private pool to a fresh
  strict test network.
- **`mainnet`** (`xian-mainnet-1`) is a draft for rehearsals. The manifest lists
  what must be decided before it is final, under
  `genesis_build.finalization_required`.

### Products in genesis

Every bundle deploys the nameservice with its auctions and offers, the DEX and the two contracts behind DAOs,
so that nobody can take these names first. Their own repos develop them;
`contracts/product_contracts.json` pins the copies here. Other products, such as
the NFT marketplace and the stable protocol, are installed on a running network
by their own repos.

## Quick Start

You need [uv](https://docs.astral.sh/uv/) and a sibling checkout of
[`xian-cli`](https://github.com/xian-technology/xian-cli) with its own sibling
repos.

```bash
uv run --project ../xian-cli python ./scripts/validate-manifests.py
```

To see a network in action, start a localnet with
[`xian-cli`](https://github.com/xian-technology/xian-cli#local-networks) or
[`xian-stack`](https://github.com/xian-technology/xian-stack#quick-start). Both
read the `local` manifest.

## Changing Assets

| Change | What to do |
| --- | --- |
| Network parameters | edit `networks/<name>/manifest.json`; see the [network notes](networks/README.md) |
| System contracts | edit the source under `contracts/`; see the [contract notes](contracts/README.md) |
| Nameservice, DEX or DAO contracts | change them in their own repo, then run `scripts/sync-product-contracts.py` |
| Mainnet balances | edit `contracts/mainnet_allocations.json`, then run `scripts/sync-mainnet-allocations.py` |
| Balances of the old network | run `scripts/cutover_allocations.py` with a snapshot; see the [contract notes](contracts/README.md#balances-of-the-old-network) |
| Token factory templates | edit `contracts/templates/`, then run `scripts/generate_token_factory_artifacts.py --write` |

Validate after each change. Once a network's genesis is final, its copies stay as
they are.

The [launch scripts](scripts/README.md#writing-launch-files) stage a complete
set of files before updating an existing draft. Supply public account records
only. The scripts validate their fields and require each contract they use
to appear exactly once. Keep the checksum files with each review. Install
a reviewed cutover with `scripts/sync-mainnet-allocations.py --cutover-dir DIR`
and repeat with `--check` to verify the copies. Wait for both checks and
manifest validation to finish before distributing the outputs.

## Principles

- **Network first.** This repo describes networks and committed chain assets, not
  node runtime behavior or image builds.
- **Only what genesis needs.** A contract belongs here when it is part of a
  network's genesis. Products that are installed later keep their bundles,
  bootstrap scripts and tests in their own repos.
- **Explicit manifests.** Anything a network depends on is visible in a committed
  file, not inferred at deploy time.

## Key Directories

- `networks/` — the manifests of the `local` and `mainnet` networks
- `contracts/` — genesis bundles, contract sources, product pins and allocations
- `contracts/templates/` — source templates for token-factory children
- `scripts/` — validation, and the sync tools for products and allocations
- `tests/` — genesis builds, system contract behavior and launch policy
- `docs/` — architecture, backlog and notes on privacy and validator delegation

## Validation

```bash
uv run --project ../xian-cli python ./scripts/validate-manifests.py
uv run --project ../xian-cli --group dev python -m pytest -q tests
```

The script validates manifest schemas, cross-references, generated system
artifacts and committed contract assets. The tests build each network's genesis
from its declared bundle, check the staged VM profiles, and exercise system
contract authorization.

## Related Docs

- [AGENTS.md](AGENTS.md) — guidance for AI agents and contributors
- [networks/README.md](networks/README.md) — manifest rules and the mainnet draft
- [contracts/README.md](contracts/README.md) — bundles, system contracts and account keys
- [docs/README.md](docs/README.md) — index of internal docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — components and dependency direction
- [docs/BACKLOG.md](docs/BACKLOG.md) — open work and follow-ups
- [docs/PRIVACY_NETWORK_PACKAGING.md](docs/PRIVACY_NETWORK_PACKAGING.md) — local-only private payment bundle
- [docs/VALIDATOR_DELEGATION.md](docs/VALIDATOR_DELEGATION.md) — validator delegation manifest model

## License

MIT, see [LICENSE](LICENSE).
