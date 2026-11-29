# Local private-payment bootstrap

The ordinary `local` and draft `mainnet` bundles disable private pools. They deploy neither a proof registry nor a private-payment contract. A launch rehearsal with real assets requires a separate review and decision.

For a **fresh local experiment**, give `xian.genesis_builder.build_local_network_genesis` the following inputs in addition to the normal funded account records, consensus keys, fee policy and genesis time.

| Genesis input | Value |
| --- | --- |
| `network` | `local-matrict` |
| `contracts_dir` | This repository's `contracts` directory |
| `runtime_features` | `{"zk": false, "matrict": true}` |
| `matrict_pool_id` | 32 fresh random bytes encoded as 64 lowercase hex characters. Generate once per independent network and distribute the same value to its validators. |
| `account_policy` | Strict version 2 with an explicitly chosen `transition_chi` |
| `account_records`, `validators` | Records for all funded accounts and authorities, and dedicated ML-DSA-65 validator keys |

Pin the chain ID, pool ID, source revisions and resulting genesis hash together. The `local-matrict` bundle adds only `con_native_shielded_pool` to the ordinary local bundle. It admits native XIAN in units of 0.00000001 XIAN after the depositor approves the pool. No account credentials, public endpoints or funded production identities are provided by this bundle. Use the wallet and node versions that implement its exact record and verifier.

Existing networks replay under their original genesis, configuration and execution revision. Legacy proof approvals and ciphertext do not transfer value into this pool. [Historical configuration, catalogs and source](https://github.com/xian-technology/xian-configs/tree/a97bd47b612e924f5894b225de2370c4765129b1)
