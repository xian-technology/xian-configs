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
- `genesis_sha256` pins a network's genesis: the SHA-256 of the exact
  `config/genesis.json` bytes `xian node init` installs (canonical encoding,
  so `sha256sum <home>/config/genesis.json` on any node prints it). When it is
  set, `node init`, `network join --init-node`, and the operator bundle refuse
  any other genesis. Remote deployment checks the prepared node home's genesis
  when given the pinned manifest. `scripts/validate-manifests.py` rebuilds the
  bundle genesis and rejects a stale pin. Pin it once a network's genesis is
  fixed. The `local` bundle follows the current contracts and leaves the hash
  unset. A draft `mainnet` must list pinning it
  under `genesis_build.finalization_required`; once `genesis_build.status` is no
  longer `draft-rehearsal`, the validator requires the pin.
- The draft mainnet uses `local_build` and pins the unmodified CometBFT 0.40.0
  source commit and archive checksum used for that rehearsal. Its build record
  omits `cometbft_abci_flush_patch_sha256`. The current stack recipe also pins
  the 2 ms ABCI socket patch in that field. Select and rehearse the exact
  recipe and pin its integrated registry image by digest before finalization. The validator requires a registry image once the draft status is
  removed.
- A release recipe cannot name its own containing Git commit. A metadata-only
  follow-up can pin the preceding source commit after proving its contract and
  code trees are unchanged. The complete image build manifest is authoritative
  for build inputs; a packaged operator manifest preserves normalized recipe
  fields and does not independently attest the complete toolchain recipe.
- The `local` bundle serves the single-node dev node and multi-node
  localnets (including the 5-validator end-to-end and protocol-safety runs,
  whose genesis sets the localnet's own validators and founder).
- The canonical `mainnet` bundle is a draft rehearsal manifest for
  `xian-mainnet-1`. It derives genesis from `contracts_mainnet.json`, starts
  from one bootstrap validator and disables private pools. Finalization requires
  accepted allocations, seeds, image pins and release inputs.
- The `local-matrict` genesis bundle adds the experimental native private pool
  to a new strict local test network. It requires explicit genesis inputs.
  [Local pool setup](../docs/PRIVACY_NETWORK_PACKAGING.md)

```mermaid
flowchart LR
  Manifest["Network manifest"] --> Genesis["Rendered genesis"]
  Bundle["Contract bundle"] --> Genesis
  Manifest --> P2P["P2P seeds and snapshots"]
  Manifest --> Runtime["Runtime image provenance"]
  CLI["xian-cli"] --> Manifest
  Deploy["xian-deploy and xian-stack"] --> Manifest
```
