# xian-configs

`xian-configs` is the canonical repository for Xian network definitions and
committed chain assets. The CLI, stack and deployment tools read its network
manifests and contract bundles to build a reproducible genesis.

This repo is network-first and asset-centric. It does not contain node
runtime behavior, image build definitions, or operator command surfaces.

## Quick Start

Use this repo to:

- define or review a network manifest under `networks/`
- maintain committed contract assets under `contracts/`

Validate manifests and contract assets locally:

```bash
uv run --project ../xian-cli python ./scripts/validate-manifests.py
uv run --project ../xian-cli --group dev python -m pytest -q tests
```

## Asset Model

`xian-configs` is intentionally data-heavy. It describes the assets that
other repos consume; it does not run nodes or build images itself.

| Asset type | Location | What it answers | Primary consumers |
| --- | --- | --- | --- |
| Network manifest | `networks/<name>/manifest.json` | Which chain exists, what its chain ID is, which genesis and release inputs it uses | `xian-cli`, `xian-deploy`, `xian-stack` |
| Genesis and built-ins | `contracts/`, network assets | Which contracts are part of canonical committed chain state | `xian-abci`, `xian-cli` |

The usual flow is:

```mermaid
flowchart LR
  Asset["xian-configs asset"] --> CLI["xian-cli resolves and validates"]
  CLI --> Runtime["xian-stack or xian-deploy performs core runtime work"]
  Runtime --> Chain["Configured Xian chain"]
  Chain --> Apps["xian-py and xian-js apps"]
```

Post-genesis products such as the DEX, NFT marketplace, stable protocol, and
reference SDK workflows live in their owning repos. They may consume a running
network created from this repo, but they are not part of this network catalog.

## Principles

- **Network-first.** This repo describes networks and committed chain
  assets, not node runtime behavior or image builds.
- **Products are repo-owned.** Post-genesis products and SDK examples are not
  described in this repo. Their owning repos keep their contract bundles,
  bootstrap scripts, app code, and tests.
- **Committed assets only when canonical.** Contract assets belong here when
  they are part of a canonical network or system-level generated asset. General
  runtime code and product bootstrap code live in the owning repos.
- **Explicit manifests, no implicit setup.** Anything a network depends on
  should be visible in a committed manifest, not inferred at deploy time.

## Key Directories

- `networks/` — manifests and genesis files for the canonical networks:
  `local/` (development and localnets) and `mainnet/`.
- `contracts/` — canonical contract manifests and source assets referenced by
  the networks above.
- `contracts/templates/` — source templates used to generate reusable contract
  assets such as token-factory children.
- `scripts/` — validation helpers for manifests, generated system
  assets, and contract bundles.
- `docs/` — repo-local architecture, backlog, and packaging notes.

## Main Consumers

- `xian-cli` — network packaging, contract-bundle validation, and
  generic client automation
- `xian-stack` — runtime images and native localnets; node images
  consume only core network assets from this repo
- `xian-deploy` — remote host deployment

## Validation

```bash
uv run --project ../xian-cli    python ./scripts/validate-manifests.py
```

The script validates manifest schemas, cross-references, generated system
artifacts, and committed network contract assets.
The tests build each network's genesis from its declared bundle, check the
staged VM profiles, and exercise system contract authorization.

## Related Docs

- [AGENTS.md](AGENTS.md) — repo-specific guidance for AI agents and contributors
- [docs/README.md](docs/README.md) — index of internal docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — major components and dependency direction
- [docs/BACKLOG.md](docs/BACKLOG.md) — open work and follow-ups
- [docs/PRIVACY_NETWORK_PACKAGING.md](docs/PRIVACY_NETWORK_PACKAGING.md) — local-only native private payment bundle and archival replay
- [docs/VALIDATOR_DELEGATION.md](docs/VALIDATOR_DELEGATION.md) — validator delegation manifest model
