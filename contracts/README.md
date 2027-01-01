# Contracts

## Purpose
The canonical source of every contract that a Xian network deploys at genesis, and the
bundles that select and configure them.

## Contents

- `currency.s.py`, `foundation.s.py`, `rewards.s.py`, `chi_cost.s.py` — XIAN, foundation funds,
  rewards and the price of chi
- `validators.s.py`, `validator_penalties.s.py`, `governance.s.py`, `dao.s.py` — membership,
  penalties, proposals and the treasury
- `token_factory.s.py` — creates tokens; built from [templates/](templates/README.md)
- `time_checkpoints.s.py` — trusted block times for other contracts
- `con_nameservice.s.py`, `con_name_auctions.s.py`, `con_name_offers.s.py`, `con_pairs.s.py`, `con_dex.s.py`, `con_dex_helper.s.py`,
  `con_dao_power.s.py`, `con_dao_factory.s.py` — copies of product contracts
- `con_foundation.s.py` — the DAO of the Xian Foundation, only in the mainnet bundle
- `con_native_shielded_pool.s.py` — private payments, only in the `local-matrict` bundle
- `contracts_*.json` — the genesis bundles
- `product_contracts.json`, `mainnet_allocations.json` — pins of the copies, and the draft
  mainnet balances

## Notes
- Treat these as committed shared fixtures, not ad hoc local experiments.
- Contract changes here affect multiple repos that consume canonical network assets.
- The standard bundles are `contracts_local.json` and `contracts_mainnet.json`.
  `contracts_local-matrict.json` adds the native private-payment contract for a
  fresh opt-in local network. [Local pool setup](../docs/PRIVACY_NETWORK_PACKAGING.md)
- Every bundle deploys immutable `time_checkpoints` with protocol version 1.
  Consumers request the current positive VM height before accepting custody,
  then read its immutable successor timestamp. Only the reserved Node keeper
  can mark the service ready or process up to 32 older FIFO requests; the
  service has no callbacks or asset methods. An older runtime that does not
  run this keeper cannot accept requests. Product bundles declare this platform
  dependency instead of deploying their own copy.
- The `validators` constructor args in those bundles must pin the full shipped
  validator policy surface explicitly rather than relying on contract defaults.
- Every bundle deploys `validator_penalties` before `validators`. The coordinator
  tracks bounded penalty jobs, serves unbond views and validates proposal
  arguments and genesis escrow. Only `validators` changes membership, stake
  and currency balances. Standalone harnesses must deploy both in order.
  The launch policy suite reserves at least 44 KiB below the 1 MiB compiled
  IR limit for each contract.
- Every bundle also deploys the nameservice (`con_nameservice`) with its auctions
  (`con_name_auctions`) and offers (`con_name_offers`), which it allows from the start, the DEX
  (`con_pairs`, `con_dex`, `con_dex_helper`) and the two contracts behind DAOs
  (`con_dao_power`, `con_dao_factory`), so nobody can take these names first.
  The DEX requires a different pair for every hop of a quote or swap, even
  when the route returns to its starting token.
  Their own repositories develop them. `product_contracts.json` pins the
  copies here. Update both with `../scripts/sync-product-contracts.py`; after
  a network's genesis is final, its copies stay as they are.
- Genesis deploys contracts as `sys`, an account nobody can sign for. Name the
  manager of a contract in its `constructor_args`. The genesis builder refuses a
  bundle in which `sys` gets a role or a balance. A fresh localnet gives the
  roles of `local_founder_account` to its own founder.
- The draft mainnet bundle names its placeholder validator as nameservice manager
  and DEX owner, and keeps name registration closed. Both accounts can hand their
  role over later, and the successor has to accept it. The last validation before mainnet requires a
  custody record or deployed code for each of them.
- `con_dao_power` and `con_dao_factory` have no manager. The bundles fix how long
  unlocked voting tokens stay in the contract: three days, for every DAO of the
  network. It can never be changed after genesis.
- `mainnet_allocations.json` is the source file for mainnet currency genesis
  balances. Run `../scripts/sync-mainnet-allocations.py` after editing it, then
  validate with `../scripts/validate-manifests.py`. Each holder appears once,
  as a lowercase 64-hex account key or a system contract name (a `con_` name
  other than `con_foundation`, which genesis deploys, is refused: its first
  deployer would own the balance), with its balance as a
  plain decimal string (no sign or exponent, at most 30 fractional digits).
  Version 1 accepts only XIAN balances. Additional asset fields are rejected.
  Compare the holder count and total supply from the sync with the source
  ledger. Manifest validation builds mainnet genesis even in rehearsal and
  checks every rendered XIAN balance and total supply against the allocation
  file. For final mainnet, validation checks that every funded named
  account has compiled code in the pinned genesis. Separately verify that
  its spend policy works. Validators pay from the share of `dao` with a
  `dao_payout` vote, which runs seven days later unless enough of them cancel it.
  Final validation also requires strict account policy v2 in the rendered
  genesis. The draft bundle supplies no account registry, so changing
  only the manifest status and digest cannot qualify it for launch.

Native currency and factory token transfers reject uppercase, mixed-case
and whitespace-padded 64-hex account spellings.
`currency.validate_account` also enforces the 511-byte storage-key boundary;
validator reward keys and slash destinations use the same validation before
they can affect payouts.
Account keys exclude the VM's reserved `:` and `.` storage separators.
Currency genesis requires `initial_balances` as its only constructor argument.
Each account appears once. The contract checks every account, refuses negative
balances and computes `metadata["total_supply"]` from the allocations.
Supply must be positive.

The two local bundles identify the preset founder's allocation with
`local_founder_account` on the currency entry. A preset genesis keeps the
listed balances. A fresh localnet assigns that one allocation to its supplied
founder. The builder rejects a missing allocation or a collision with another
recipient. Mainnet uses the allocation ledger without any redirection.

Only the governance contract can call `currency.change_metadata`. Proposals
may change the name, symbol, logo URL, logo SVG or website. The optional
vault has no currency metadata authority.

The foundation uses that account validation for its withdrawal owner.
`change_owner` nominates a successor. The current owner can cancel until the
nominee calls `accept_ownership`. Chi conversion rates must be positive integers no larger
than `10**61 - 1` at both initialization and governance updates.

## Wallet and Governance Boundaries

`vault.s.py` requires distinct owners with valid currency accounts and a
positive integer quorum no larger than the owner count. At least one owner
must remain. A quorum-approved `addOwner` creates an invitation. Only the
invitee can accept it, and a quorum can revoke it with `removeOwner`.
Transaction execution counts approvals from current owners. The
canonical network bundles omit this optional vault asset.

State-patch proposals require the node's ID format
(`[a-z0-9][a-z0-9_-]{2,127}`) and a lowercase 64-hex SHA-256 digest.
Votes must complete no later than the patch's activation height.
An approval in that block is available to the block's commit-boundary patch
phase. After that height, members must submit a new proposal with a future
activation height and matching patch bundle.

## Protocol upgrades

The chain's execution schedule (`__execution_policy`) names the protocol each
height runs under. Every bundle pins the timing of its genesis schedule in a
top-level `execution_schedule` object beside `contracts` and `extension`:
`min_lead_blocks` (the node's floor between an upgrade's approval and its
activation) and `cancel_cutoff_blocks` (an upgrade can be cancelled until this
many blocks before it activates). Both are fixed at genesis. Public networks
use 10,000 / 1,000. The local bundles use 20 / 5, so localnets can rehearse an
upgrade in minutes.

Governance approves protocol changes at its normal or emergency threshold:

- `propose_protocol_upgrade(protocol, components, activation_height, summary,
  uri, emergency)` names the new protocol number (at least 2) and its eight
  components (`execution_revision`, `gas_schedule`, `bytecode_version`,
  `set_codec`, `compiler_admission_revision`, `tx_admission_revision`,
  `account_authorization_revision`, `state_root`). The activation height must
  lie at least `min_upgrade_delay_blocks` (emergency:
  `emergency_upgrade_delay_blocks`) after the proposal's block.
- `propose_protocol_cancel(protocol, summary, emergency)` removes the upcoming
  upgrade to that protocol.

The bundles pin both delays and `upgrade_lead_floor_blocks`, which must equal
the genesis `min_lead_blocks`. Public networks use 1,209,600 / 86,400 / 10,000
blocks; the local bundles 40 / 20 / 20. The contract defaults are the public
values.

On approval, governance only marks the proposal in `protocol_changes[block,
proposal_id]` and emits `ProtocolChangeApproved`. The node applies marked
proposals to the schedule at the end of that block and writes the outcome to
the proposal's status: `scheduled` for an upgrade, `applied` for a cancel
(and `cancelled` for the upgrade it removes), or `refused` when the node's
rules reject it. For example, an approval later than `min_lead_blocks` before
the activation height is refused. Contracts cannot read the schedule; clients
query `/execution_schedule` and `/protocol_status` on a node.

## Shares at launch

The supply is always 111,111,111 XIAN. The sync, the cutover tool and the validation
refuse another sum.

| Holder | XIAN | For |
|---|---|---|
| `con_foundation` | 1,000,000 | the Xian Foundation |
| `validators` | 500,000 for each of up to five first validators | the bonus stakes of `genesis_bonuses` |
| old addresses | their old balance, and top-ups | see [below](#balances-of-the-old-network) |
| `dao` | everything else | votes of the validators |

A bonus is the whole first stake of a validator. It stays staked for a year:
[Bonus of the first validators](../docs/VALIDATOR_DELEGATION.md#bonus-of-the-first-validators).

`con_foundation` runs the source that `con_dao_factory` deploys, and
`sync-product-contracts.py` keeps the two equal. It also owns `foundation`, so a share
of the fees that validators vote for the foundation goes to `con_foundation`.
Its three members have one vote each:

| Rule | Value | Meaning |
|---|---|---|
| `early_close` | true | two votes for a payment end the vote |
| `delay_seconds` | 0 | then anybody can execute it at once |
| `quorum_percent`, `approval_percent` | 60 | one vote alone never pays |
| `voting_seconds` | 604,800 | a proposal without two votes ends after seven days |
| `quorum_votes`, `proposal_votes` | 0 | always so for members with seats |

An abstention counts for the quorum. One vote for a payment and one abstention
therefore approve it after seven days, so vote against what you don't want.
Two members can replace the third with two calls of
`con_dao_power.set_seats` in one proposal. A replaced member still has a vote on
proposals that were open before, so settle those first.

The draft names people who don't exist: one validator and three members whose
keys everybody can make. `../scripts/launch_people.py` puts the real ones in. Final validation refuses all four, and requires a public
key record for every operator and member.

## Balances of the old network

The old addresses are Ed25519 keys, but the new network accepts only accounts
with post-quantum keys. Genesis therefore lists these addresses, and each of them
can register new keys once while `enrollment_open` is true.
`../scripts/cutover_allocations.py` builds the inputs from a snapshot, and
`../scripts/old_chain_snapshot.py` makes the snapshot from an export of the old node:

```json
{
  "schema": "xian.balance_snapshot.v1",
  "source": {"chain_id": "...", "height": 1, "block_hash": "..."},
  "totals": {"XIAN": "12.5", "USDC": "3"},
  "balances": [{"address": "<64 hex>", "XIAN": "12.5", "USDC": "3"}]
}
```

```bash
uv run --project ../../xian-cli python ../scripts/old_chain_snapshot.py \
  --export exported_state.json --next-block next-block.json \
  --usdc-contract <name on the old network> --output-dir .
uv run --project ../../xian-cli python ../scripts/cutover_allocations.py \
  --snapshot snapshot.json --records records.json --output-dir cutover
```

`next-block.json` is the reply of an old node to `/block?height=` one after the export.
Its header has the same application hash as the export, so it proves the height.
The reply must be successful. Both tools check the source chain ID, positive
integer height and 64-digit hexadecimal block hash before writing outputs.
To check the exact export against a separately agreed digest, add
`--sha256 "$EXPORT_SHA256"` to the snapshot command. It refuses an empty
value, including an unset variable expanded by the shell.
Use a USDC contract distinct from `currency`. A negative validator deposit, a
non-list genesis or a malformed amount stops conversion before the snapshot
is written. Plain fractional numbers in the active stream report are stored
as decimal text to keep every digit.
The first tool also writes `snapshot_report.json`:

- `export`: SHA-256 of the file, and `state_sha256`, which is the same on every node
- `supply`: sum of the old balances, the supply that the old contract states, and the
  difference to 111,111,111
- `contracts`: every contract that holds XIAN or USDC, with its owner and amounts. The
  XIAN stays with `dao`, and the list lets the validators pay latecomers with a vote
- `masternode_deposits`: deposits of the old validators, already back in their balances
- `active_streams`, `negative_balances` and the number of approvals, which are not
  carried over

An export doesn't show open bridge transfers. Finish them before the last height. How to
export is in the
[launch plan](https://github.com/xian-technology/xian-meta/blob/main/docs/MAINNET_LAUNCH_PLAN.md#export-the-old-state).

Keep both snapshot files with `snapshot.sha256.json`. The cutover script
verifies the snapshot and report before using the balances.

The second tool writes four documents and their hashes in `cutover.sha256.json`.

- `mainnet_allocations.json` pays the holders out of the share of `dao`, so the
  supply stays 111,111,111 XIAN. The notes in the file state the rule below with
  its numbers.
- `mainnet_account_registry.json` has the policy, your key records and the list.
- `usdc_balances.json` lists the USDC balances. No USDC contract is part of genesis,
  so nothing pays them yet.
- `report.json` gives the SHA-256 of the exact snapshot bytes used for payment,
  the sums and everything that was not carried over. XIAN from contract names,
  invalid keys and addresses in uppercase stays with `dao`.

| Old balance | On the new network |
|---|---|
| 10 XIAN or more | the same balance |
| less than 10 XIAN, at least 1 USDC | exactly 10 XIAN: the upgrade costs 8.192, the rest pays a few transactions |
| less than 10 XIAN and less than 1 USDC | nothing; the XIAN stays with `dao` |

`--minimum-xian` and `--minimum-usdc` set the two numbers. An XIAN minimum below the
price of an upgrade is refused. With `--bridge-address` and `--wrapped-supply` the
tool also checks that the old bridge holds as much XIAN as is wrapped on Solana.

Totals that don't match and addresses that appear twice are refused. The same
inputs give the same bytes. An address in `--records` follows the same rule, but is
not listed and gets no top-up, because it already has new keys. Always rerun
with the original shares before payments (`--base`). Keep the generated notes
intact. They identify a prior cutover even if all holders now have key records,
so the tool can refuse to pay them again. Compare every output with a second
run from the approved original inputs. Use the
[verified installation commands](../scripts/README.md#review-and-install)
to copy the first two files, record the checksums, update the bundle and
check the result.

## Validator and account keys

To build a strict genesis from a contract bundle, add a top-level
`account_registry` object beside `contracts` and `extension`. It has these fields.

- `policy` is a version 2 policy such as
  `{"version": 2, "transition_chi": 4096}`. Its positive transition cost must
  fit the transaction chi limit. Rehearse registration, rotation and recovery
  with real signed envelopes. Check the wallet's supplied chi against both
  this cost and the governed transaction minimum for each signed wire size.
  Repeat the checks before changing those minimums.
- `records` maps each lowercase 64-hex account handle to the public
  `xian_accounts.hybrid.AccountRecord.to_dict()` object. Use fresh epoch-zero
  records with distinct active and recovery keys. Never include secret keys.
- `legacy` is optional and names the old Ed25519 addresses that can register keys
  once. It needs `"enrollment_open": true` in the policy. A vote can close this
  later, but never open it again.

Give a record to every validator account and validator reward key, and to every
funded public key that is not listed.
Final mainnet validation also checks that the foundation owner has a registry
record or deployed contract code, even when its balance is zero. Confirm
control of each account independently before publishing the digest. A record
binds the supplied keys to a handle without proving that the intended owner
controls those keys. Review other asset recipients separately.

Bundle registry inputs cannot be combined with caller-supplied policy or
records. The builder rejects duplicate JSON keys. Pin the exact rendered
genesis and verify the operator package against that pin.

A fresh network may supply `genesis_consensus_keys` to the `validators`
constructor. Supply exactly one lowercase 3,904-character ML-DSA-65 public key
per genesis member, indexed by the unchanged 64-hex account handle. The node
must use the same consensus suite and signing keys in the Malachite genesis. The
canonical local and draft mainnet recipes omit this option.

In that configuration, a new operator calls `validators.register` directly
from its account with `consensus_public_key` and `consensus_proof`. The latter
is a lowercase hex encoding of a 3,309-byte, pure ML-DSA-65 signature with an
empty FIPS 204 context. Join the following UTF-8 lines with LF and omit the
trailing LF.

```text
xian-validator-key-v1
<chain_id>
<operator_account>
<lowercase_consensus_public_key_hex>
```

The operator proves possession once. Re-registration of the same account uses
the original key and omits both arguments. To replace an operator or its
consensus key, admit a new member under a distinct binding and remove the old
member using the normal validator selection rules. Historical evidence and
rewards keep their original account mapping. Only `validators` records bindings.
Generate and back up account, recovery and consensus signing keys separately.

`token_factory.create_token` creates a plain fungible token by default.
Set `enable_permits=True` to include [XSC002 account permits](templates/README.md)
at deployment. Only that token can write its allowances and owner nonces.

`currency.permit` verifies a registered owner's active hybrid proof using
`crypto.verify_account`. Each successful permit replaces one allowance and
advances `currency.permit_nonces:OWNER`, starting at zero. Only the spender
can submit a permit with a nonempty context. Ordinary `approve` and
`transfer_from` use the same allowance state, so `approve(amount=0)` does not
cancel a signed permit that is still unredeemed: it stays valid until its
deadline. To cancel it, consume its nonce with any permit, for example an
amount of zero, or rotate the account, which invalidates every unredeemed proof.
In a strict genesis each funded key needs a custody record or an entry in the
`legacy` list, see [Balances of the old network](#balances-of-the-old-network).
