"""The names, the DEX and the DAO factory exist from the genesis block on."""

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest
from xian.genesis_builder import build_bundle_network_genesis

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
PRODUCTS = (
    "con_nameservice",
    "con_name_auctions",
    "con_name_offers",
    "con_pairs",
    "con_dex",
    "con_dex_helper",
    "con_dao_power",
    "con_dao_factory",
)
ROLES = ("con_nameservice.manager", "con_pairs.owner", "con_pairs.feeTo")


def _script(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), ROOT / "scripts" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validate_manifests = _script("validate-manifests")
sync = _script("sync-product-contracts")


def _bundle(root, network):
    return json.loads((root / "contracts" / f"contracts_{network}.json").read_text())


@pytest.fixture
def assets(tmp_path, monkeypatch):
    shutil.copytree(
        ROOT / "contracts", tmp_path / "contracts", ignore=shutil.ignore_patterns("__pycache__")
    )
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    return tmp_path


@pytest.mark.parametrize(("network", "names_open"), [("local", True), ("mainnet", False)])
def test_genesis_deploys_the_products_under_one_account(network, names_open):
    genesis = build_bundle_network_genesis(
        chain_id="xian-product-test-1",
        network=network,
        genesis_time="2026-01-01T00:00:00Z",
        contracts_dir=ROOT / "contracts",
    )
    state = {entry["key"]: entry["value"] for entry in genesis["abci_genesis"]["genesis"]}
    assert [name for name in PRODUCTS if f"{name}.__xian_ir_v1__" not in state] == []
    [validator] = state["validators.active_validators"]
    assert {state[role] for role in ROLES} == {validator}
    assert state["con_nameservice.enabled"] is names_open
    assert state["con_nameservice.mint_price"] == 500
    assert state["con_nameservice.forever_price"] == 10_000
    assert state["con_nameservice.contracts_allowlist"] == [
        "con_name_auctions",
        "con_name_offers",
    ]
    assert state["con_dao_factory.power_contract"] == "con_dao_power"
    assert state["con_dao_power.unlock_seconds"] == 3 * 24 * 60 * 60


@pytest.mark.parametrize("network", ["local", "local-matrict", "mainnet"])
def test_every_bundle_must_deploy_each_product(assets, network):
    path = assets / "contracts" / f"contracts_{network}.json"
    bundle = json.loads(path.read_text())
    bundle["contracts"] = [c for c in bundle["contracts"] if c["name"] != "con_dex"]
    path.write_text(json.dumps(bundle))
    with pytest.raises(SystemExit, match=f"con_dex.*contracts_{network}.json"):
        validate_manifests.validate_product_contracts()


def test_a_changed_copy_of_a_product_is_refused(assets):
    validate_manifests.validate_product_contracts()
    copy = assets / "contracts" / "con_dex.s.py"
    copy.write_text(copy.read_text() + "\n")
    with pytest.raises(SystemExit, match="con_dex.s.py"):
        validate_manifests.main()


@pytest.fixture
def workspace(tmp_path):
    """A workspace whose product repo has moved on from the copy in xian-configs."""
    product = tmp_path / "xian-shop"
    (product / "src").mkdir(parents=True)
    source = "# new source\n"
    (product / "src" / "con_shop.py").write_text(source)
    digest = hashlib.sha256(source.encode()).hexdigest()
    entry = {"name": "con_shop", "path": "src/con_shop.py", "sha256": digest}
    (product / "contract-bundle.json").write_text(
        json.dumps({"version": "2.0.0", "contracts": [entry]})
    )
    contracts = tmp_path / "xian-configs" / "contracts"
    contracts.mkdir(parents=True)
    (contracts / "con_shop.s.py").write_text("# old source\n")
    pin = {
        "name": "con_shop",
        "bundle": "xian-shop/contract-bundle.json",
        "version": "1.0.0",
        "sha256": "0" * 64,
    }
    (contracts / "product_contracts.json").write_text(json.dumps([pin]))
    return tmp_path, contracts, digest


def test_sync_takes_over_the_source_and_its_pin(workspace):
    root, contracts, digest = workspace
    assert sync.sync(contracts, root, check=True) == ["con_shop 1.0.0 -> 2.0.0"]
    assert (contracts / "con_shop.s.py").read_text() == "# old source\n"

    assert sync.sync(contracts, root, check=False) == ["con_shop 1.0.0 -> 2.0.0"]
    assert (contracts / "con_shop.s.py").read_text() == "# new source\n"
    [pin] = json.loads((contracts / "product_contracts.json").read_text())
    assert (pin["version"], pin["sha256"]) == ("2.0.0", digest)
    assert sync.sync(contracts, root, check=True) == []


def test_sync_refuses_a_source_its_own_bundle_does_not_pin(workspace):
    root, contracts, _ = workspace
    (root / "xian-shop" / "src" / "con_shop.py").write_text("# edited\n")
    with pytest.raises(SystemExit, match="con_shop"):
        sync.sync(contracts, root, check=False)
    assert (contracts / "con_shop.s.py").read_text() == "# old source\n"


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_sync_check_verifies_the_copy_even_if_its_pin_is_current(workspace, damage):
    root, contracts, _ = workspace
    sync.sync(contracts, root, check=False)
    copy = contracts / "con_shop.s.py"
    if damage == "missing":
        copy.unlink()
    else:
        copy.write_text("# stale\n")

    assert sync.sync(contracts, root, check=True) == ["con_shop.s.py differs from its source"]
    assert (copy.read_text() if copy.exists() else None) == (
        None if damage == "missing" else "# stale\n"
    )
    sync.sync(contracts, root, check=False)
    assert copy.read_text() == "# new source\n"
    assert sync.sync(contracts, root, check=True) == []


def test_sync_command_checks_products_and_generated_foundation_without_writing(
    workspace, monkeypatch, capsys
):
    root, contracts, _ = workspace
    (contracts / "con_dao_factory.s.py").write_text('DAO_SOURCE = "foundation"')
    monkeypatch.setattr(sync, "CONTRACTS_DIR", contracts)
    monkeypatch.setattr(sync, "WORKSPACE", root)
    monkeypatch.setattr(sys, "argv", ["sync-product-contracts.py", "--check"])
    assert sync.main() == 1
    assert "con_foundation.s.py" in capsys.readouterr().out
    assert not (contracts / "con_foundation.s.py").exists()
    assert json.loads((contracts / "product_contracts.json").read_text())[0]["version"] == "1.0.0"

    monkeypatch.setattr(sys, "argv", ["sync-product-contracts.py"])
    assert sync.main() == 0
    assert (contracts / "con_foundation.s.py").read_text() == "foundation"
    monkeypatch.setattr(sys, "argv", ["sync-product-contracts.py", "--check"])
    assert sync.main() == 0
    assert "the product contracts are current" in capsys.readouterr().out
    (contracts / "con_shop.s.py").unlink()
    assert sync.main() == 1
    assert "con_shop.s.py" in capsys.readouterr().out
