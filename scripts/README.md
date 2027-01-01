# Scripts

## Purpose
Helpers that generate and validate the committed network assets.

## Contents

- `validate-manifests.py` checks canonical network manifests,
  generated system assets, and contract bundles.
- `sync-product-contracts.py` copies the name, DEX and DAO contracts
  from the sibling checkouts `xian-names`, `xian-dex` and `xian-dao` and
  updates their pins in `contracts/product_contracts.json`. It also writes
  `con_foundation.s.py`, which is the DAO source inside the copied factory
  (`foundation_contract.py`). `--check` only reports outdated copies.
- `generate_token_factory_artifacts.py --write` builds `token_factory.s.py` from the
  [templates](../contracts/templates/README.md). `--check` only verifies it.
- `sync-mainnet-allocations.py` copies the accepted mainnet allocation source
  from `contracts/mainnet_allocations.json` into the mainnet contract bundle.
  `mainnet_allocations.py` parses that file for both scripts and refuses any
  entry that would not reach genesis exactly as written. If
  `contracts/mainnet_account_registry.json` exists, it goes into the bundle too.
- `launch_people.py` puts the operators with their bonus stakes, the three foundation
  members, the two managers and all public key records into the mainnet draft. Run
  it before `cutover_allocations.py`. It refuses allocations marked as already
  paid by a cutover. Each operator needs a distinct ML-DSA-65 public consensus
  key in lowercase hex. Use the public output of `xian keys validator generate
  --validator-key-type ml_dsa_65 --out-dir <private-directory>`. Keep the seed
  file private. To change the roster afterwards, start with the original
  shares and repeat the cutover. For a rehearsal, run it with throwaway
  accounts in a copy of this repository.
- `old_chain_snapshot.py` turns the exported state of an old node into a balance snapshot. It
  reads the file piece by piece, credits the deposits of the old validators to
  their owners and reports what somebody has to decide.
- `cutover_allocations.py` turns a [balance snapshot](../contracts/README.md#balances-of-the-old-network)
  of the old network into the allocation, the list of addresses that may upgrade and a report.

## Writing launch files

Use the `xian-cli` Python environment for launch preparation. Supply
`--records` as a JSON object mapping lowercase 64-hex handles to
[public account records](../contracts/README.md#validator-and-account-keys).
Keep wallet backups and seeds separate. An invalid record stops the command
before publication, even for an account outside the operator roster.
Verify ownership independently.

The cutover needs exactly one `chi_cost` contract with a positive integer
`initial_rate` below 10⁶¹. The transition cost must fit an unsigned 64-bit
integer and the network's transaction limit. Sync and validation compare
registry values by JSON type. For example, write `4096` for the integer
transition cost. A decimal such as `4096.0` changes the approved input.

### Review and install

Use a fresh directory for each snapshot and cutover. Keep `snapshot.sha256.json`
with `snapshot.json` and `snapshot_report.json`. Cutover checks both files against
the recorded SHA-256 values when reading this set. Keep `cutover.sha256.json`
with the four cutover documents. Compare the hashes against an independent
run from the same approved inputs. These local checksums detect a mixed
or damaged set. They cannot establish who approved the data.

Set `CUTOVER_DIR` to that reviewed directory. From the repository root, run

```bash
python scripts/sync-mainnet-allocations.py --cutover-dir "$CUTOVER_DIR"
python scripts/sync-mainnet-allocations.py --check --cutover-dir "$CUTOVER_DIR"
python scripts/validate-manifests.py
```

The first command verifies all four files, installs the exact allocations
and account registry in `contracts/`, updates the bundle and records the
checksums there. The second verifies the review and the installed copies
without writing. It can also check an older manual copy against a complete
review. The report and USDC balances stay in the review directory.

Ordinary sync and validation check the installed pair when checksums are
present. Older snapshots and manually copied inputs without checksum files
remain readable. They provide no proof that both files came from one run.
Regenerate launch materials from original inputs for a new launch. To replace a
review, repeat the commands with the new directory, keeping the previous set.

### Interrupted writes

Use a local filesystem with POSIX directory locks, atomic rename and file
and directory sync. The launch scripts lock their input and output directories.
A writer first makes a private `.xian-launch-write` directory durable, then
stages and syncs the regular files and backups. It restores earlier versions
on a handled replacement error and syncs the destination before removing
the marker. The original filenames remain regular files. Each rename is
atomic, so other programs that ignore the locks can see an incomplete set.
Wait for the writer and validation before copying, packaging or deploying.

If a lock is busy, wait for the other command to finish. If the marker remains,
the launch scripts refuse to consume the directory. Preserve the directory
and its `.previous` files for inspection. After a crash, regenerate the entire
set in a clean location using the reviewed original inputs.

## Notes

- Scripts here validate committed assets. They should not grow into a second runtime.
