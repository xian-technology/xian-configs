# Network Bundles

## Purpose
- This folder contains the canonical local development and draft mainnet
  manifests.

## Contents
- one directory per supported genesis bundle
- manifest data only; genesis is rendered from the bundle's contract bundle

## Notes
- Keep bundle-owned data here, not in `xian-abci` or `xian-cli`.
- Set each manifest's `name` to its network directory name. CLI resolution
  uses the directory name to locate canonical manifests.
- Bundle genesis is rendered from the matching contract bundle under
  `contracts/contracts_<bundle>.json`.
- Validator policy for active bundles is pinned explicitly in those bundles so
  the bundle behavior does not depend on hidden contract defaults.
- Every manifest pins its chain `fee_policy` in canonical form (`tx_fee_mode`,
  `max_tx_chi`, `max_block_chi`). The chi caps bound how long one transaction
  and one block can execute in every fee mode, so they are a network decision,
  not a node default. `scripts/validate-manifests.py` rejects a manifest
  without them.
- Every manifest declares `execution_schedule`
  (`min_lead_blocks`, `cancel_cutoff_blocks`): the timing of its genesis
  execution schedule. It must equal the bundle's `execution_schedule` and the
  rendered genesis. `replay_floor` is `null` at launch. Once old protocols are
  retired, it names the certified snapshot that current releases start from:
  `{"height": int, "snapshot_sha256": "<hex>", "protocol": int}`.
- `genesis_sha256` pins a network's genesis: the SHA-256 of the exact
  `config/genesis.json` bytes in canonical encoding. The operator bundle must
  match this digest. Remote deployment checks the prepared node home's genesis
  when given the pinned manifest. `scripts/validate-manifests.py` rebuilds the
  bundle genesis and rejects a stale pin. Pin it once a network's genesis is
  fixed. The `local` bundle follows the current contracts and leaves the hash
  unset. A draft `mainnet` must list pinning it
  under `genesis_build.finalization_required`; once `genesis_build.status` is no
  longer `draft-rehearsal`, the validator requires the pin.
- The draft mainnet uses `local_build` and embeds the schema 2 Malachite build
  recipe. The recipe pins the component commits, build images and the native
  node's Cargo lock digest. Accept and rehearse the exact release, then pin its
  integrated registry image by digest before finalization. The validator
  requires a registry image for a finalized manifest. The native node controls
  Malachite block production.
- A release recipe cannot name its own containing Git commit. A metadata-only
  follow-up can pin the preceding source commit after proving its contract and
  code trees are unchanged. The complete image build manifest is authoritative
  for build inputs; a packaged operator manifest preserves normalized recipe
  fields and does not independently attest the complete toolchain recipe.
- The `local` bundle serves the single-node dev node and multi-node
  localnets (including the 5-validator end-to-end runs,
  whose genesis sets the localnet's own validators and founder).
- The `mainnet` draft for `xian-mainnet-1` derives genesis from
  `contracts_mainnet.json`, uses one rehearsal validator with a bonus stake and
  disables private pools. Launch requires an approved validator roster and signing policy,
  allocations and custody, bootstrap peers, signed release inputs and image
  pins.
- The `local-matrict` genesis bundle adds the experimental native private pool
  to a new strict local test network. It requires explicit genesis inputs.
  [Local pool setup](../docs/PRIVACY_NETWORK_PACKAGING.md)

```mermaid
flowchart LR
  Manifest["Network manifest"] --> Genesis["Rendered genesis"]
  Bundle["Contract bundle"] --> Genesis
  Manifest --> Runtime["Runtime image provenance"]
  CLI["xian-cli"] --> Manifest
  Deploy["xian-deploy and xian-stack"] --> Manifest
```
