"""xian-configs ships only the networks that are used."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_only_the_local_and_mainnet_networks_are_shipped():
    networks = sorted(
        path.name for path in (ROOT / "networks").iterdir() if path.is_dir()
    )
    bundles = sorted(
        path.name for path in (ROOT / "contracts").glob("contracts_*.json")
    )
    assert networks == ["local", "mainnet"]
    assert bundles == [
        "contracts_local-matrict.json",
        "contracts_local.json",
        "contracts_mainnet.json",
    ]


def test_networks_leave_peer_and_runtime_settings_to_the_node():
    for path in (ROOT / "networks").glob("*/manifest.json"):
        manifest = json.loads(path.read_text())
        assert not {
            "p2p",
            "snapshot_url",
            "snapshot_signing_keys",
            "block_policy_mode",
            "block_policy_interval",
        }.intersection(manifest)
