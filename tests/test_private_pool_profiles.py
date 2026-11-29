import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
POOL = "con_native_shielded_pool"


def bundle(name):
    return json.loads((CONTRACTS / f"contracts_{name}.json").read_text())


@pytest.mark.parametrize("name", ["local", "mainnet"])
def test_shipped_default_has_no_pool_or_legacy_artifact_registration(name):
    manifest = json.loads((ROOT / "networks" / name / "manifest.json").read_text())
    assert manifest["runtime_features"]["zk"] is False
    assert not manifest["runtime_features"].get("matrict", False)
    assert not manifest.get("privacy_artifact_catalog")
    assert not manifest.get("shielded_relayers")
    assert not {POOL, "zk_registry"}.intersection(
        row["name"] for row in bundle(name)["contracts"]
    )


def test_opt_in_local_bundle_changes_only_the_local_pool():
    base, local = bundle("local"), bundle("local-matrict")
    assert local == {
        **base,
        "contracts": [
            *base["contracts"],
            {
                "name": POOL,
                "owner": None,
                "constructor_args": None,
            },
        ],
    }
    assert (CONTRACTS / f"{POOL}.s.py").is_file()


def test_opt_in_bundle_commits_an_empty_native_pool_to_strict_genesis():
    from nacl.signing import SigningKey
    from xian.genesis_builder import (
        build_local_network_genesis,
        build_validator_genesis_entry_from_public_key,
    )
    from xian_accounts import hybrid
    from xian_py.account_master import MasterAccountTransitionDraft

    chain = "matrict-genesis-fixture"
    founder = SigningKey.generate()
    account = bytes(founder.verify_key).hex()
    public, _ = hybrid.backend().generate_keypair()
    records = {
        account: MasterAccountTransitionDraft(chain, account, 0).active["record"]
    }
    pool_id = "42" * 32
    genesis = build_local_network_genesis(
        chain_id=chain,
        network="local-matrict",
        founder_private_key=bytes(founder).hex(),
        contracts_dir=CONTRACTS,
        validators=[
            {
                "account_public_key": account,
                "priv_validator_key": build_validator_genesis_entry_from_public_key(
                    key_type="ml_dsa_65",
                    public_key_hex=public.hex(),
                ),
            }
        ],
        account_policy={"version": 2, "transition_chi": 1000},
        account_records=records,
        runtime_features={"zk": False, "matrict": True},
        matrict_pool_id=pool_id,
        genesis_time="2026-01-01T00:00:00Z",
    )
    state = {row["key"]: row["value"] for row in genesis["abci_genesis"]["genesis"]}
    assert state["__matrict_pool_id"] == pool_id
    assert state["__runtime_features.matrict"] is True
    assert state["__runtime_features.zk"] is False
    assert (
        state[f"{POOL}.note_count"]
        == state[f"{POOL}.serial_count"]
        == state[f"{POOL}.escrow_atoms"]
        == 0
    )
    assert "zk_registry.__source__" not in state
