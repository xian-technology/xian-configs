import json
import shutil
from pathlib import Path
from xml.etree import ElementTree

import pytest
from xian.execution_policy import validate_genesis_execution_policy
from xian.fee_policy import CHI_RATE_KEY, FEE_POLICY_KEY, fee_policy_state
from xian.genesis_builder import build_bundle_network_genesis
from xian_runtime_types.encoding import encode_wire
from xian_cli.cli import main


ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = sorted((ROOT / "networks").glob("*/manifest.json"))


@pytest.mark.parametrize("manifest_path", MANIFESTS, ids=lambda path: path.parent.name)
def test_network_genesis_deploys_each_bundle_contract_on_v2(manifest_path):
    manifest = json.loads(manifest_path.read_text())
    source = manifest["genesis"]
    contracts_dir = ROOT / "contracts"
    genesis = build_bundle_network_genesis(
        chain_id=manifest["chain_id"],
        network=source["bundle"],
        genesis_time=source["genesis_time"],
        runtime_features=manifest.get("runtime_features"),
        fee_policy=manifest["fee_policy"],
        contracts_dir=contracts_dir,
    )
    validate_genesis_execution_policy(genesis)
    # Every network pins its hard chi caps explicitly, in canonical form.
    assert manifest["fee_policy"] == fee_policy_state(manifest["fee_policy"])
    entries = genesis["abci_genesis"]["genesis"]
    state = {entry["key"]: entry["value"] for entry in entries}
    assert len(state) == len(entries)
    assert state[CHI_RATE_KEY] == 500
    assert state[FEE_POLICY_KEY] == manifest["fee_policy"]
    bundle = json.loads((contracts_dir / f"contracts_{source['bundle']}.json").read_text())
    names = {entry.get("submit_as") or entry["name"] for entry in bundle["contracts"]}
    names.add("submission")
    profiles = {
        key.removesuffix(".__xian_ir_v1__"): json.loads(value)["vm_profile"]
        for key, value in state.items()
        if key.endswith(".__xian_ir_v1__")
    }
    assert profiles == dict.fromkeys(names, "xian_vm_v2")


@pytest.mark.parametrize("manifest_path", MANIFESTS, ids=lambda path: path.parent.name)
def test_the_native_token_carries_its_own_logo_and_names_the_current_site(manifest_path):
    genesis = json.loads(_bundle_genesis_bytes(json.loads(manifest_path.read_text()), ROOT / "contracts"))
    state = {entry["key"]: entry["value"] for entry in genesis["abci_genesis"]["genesis"]}
    metadata = {key: state[f"currency.metadata:token_{key}"] for key in ("logo_url", "logo_svg", "website")}
    logo = metadata.pop("logo_svg")
    assert metadata == {"logo_url": "", "website": "https://xian.technology"}

    # Wallets draw the markup themselves, so it is only shapes: nothing that loads or runs.
    assert logo.startswith("<svg ") and len(logo.encode()) <= 1024
    namespace = "{http://www.w3.org/2000/svg}"
    allowed = {"xmlns", "viewBox", "width", "height", "rx", "fill", "transform", "d"}
    for element in ElementTree.fromstring(logo).iter():
        assert element.tag in {f"{namespace}{tag}" for tag in ("svg", "rect", "path")}
        assert set(element.attrib) <= allowed
        assert not any("url(" in value for value in element.attrib.values())
    assert ElementTree.fromstring(logo).get("viewBox") == "0 0 64 64"


def _bundle_genesis_bytes(manifest: dict, contracts_dir: Path) -> str:
    source = manifest["genesis"]
    genesis = build_bundle_network_genesis(
        chain_id=manifest["chain_id"],
        network=source["bundle"],
        genesis_time=source["genesis_time"],
        runtime_features=manifest.get("runtime_features"),
        fee_policy=manifest["fee_policy"],
        contracts_dir=contracts_dir,
    )
    return encode_wire(genesis, vm_profile="xian_vm_v2")


def test_every_operator_builds_the_same_mainnet_genesis(tmp_path):
    """Operators build a bundle genesis independently: the bytes, not only the
    app hash, must not depend on where the assets live or on the run."""
    manifest = json.loads((ROOT / "networks" / "mainnet" / "manifest.json").read_text())
    copy = tmp_path / "elsewhere" / "contracts"
    shutil.copytree(ROOT / "contracts", copy, ignore=shutil.ignore_patterns("__pycache__"))

    first = _bundle_genesis_bytes(manifest, ROOT / "contracts")

    assert _bundle_genesis_bytes(manifest, copy) == first
    assert json.loads(first)["app_hash"] == json.loads(first)["abci_genesis"]["hash"]


@pytest.mark.parametrize("network", ["mainnet"])
def test_draft_operator_bundles_keep_local_build_intent_and_pin_rendered_genesis(
    tmp_path, capsys, network
):
    output = tmp_path / f"{network}-bundle"
    assert main(
        [
            "network",
            "package-operator-bundle",
            network,
            "--base-dir",
            str(tmp_path),
            "--configs-dir",
            str(ROOT),
            "--output",
            str(output),
        ]
    ) == 0
    result = json.loads(capsys.readouterr().out)
    bundled = json.loads(Path(result["manifest_path"]).read_text())
    assert bundled["node_image_mode"] == "local_build"
    assert bundled.get("node_integrated_image") is None
    assert bundled["genesis_build"]["status"] == "draft-rehearsal"
    source = json.loads((ROOT / "networks" / network / "manifest.json").read_text())
    assert bundled["node_release_manifest"] == source["node_release_manifest"]
    assert bundled["genesis"] == {"kind": "source", "source": "./genesis.json"}
    genesis = output / "networks" / network / "genesis.json"
    from xian.node_setup import genesis_sha256

    assert bundled["genesis_sha256"] == genesis_sha256(json.loads(genesis.read_text()))


@pytest.mark.parametrize("manifest_path", MANIFESTS, ids=lambda path: path.parent.name)
def test_network_genesis_schedule_matches_the_manifest_and_governance_floor(manifest_path):
    manifest = json.loads(manifest_path.read_text())
    genesis = json.loads(_bundle_genesis_bytes(manifest, ROOT / "contracts"))
    state = {entry["key"]: entry["value"] for entry in genesis["abci_genesis"]["genesis"]}
    schedule = state["__execution_policy"]
    assert {
        "min_lead_blocks": schedule["min_lead_blocks"],
        "cancel_cutoff_blocks": schedule["cancel_cutoff_blocks"],
    } == manifest["execution_schedule"]
    assert [entry["protocol"] for entry in schedule["entries"]] == [1]
    assert state["governance.metadata:upgrade_lead_floor_blocks"] == schedule["min_lead_blocks"]
