import hashlib
import importlib.util
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from xian_cli.models import read_network_manifest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "validate_manifests", ROOT / "scripts" / "validate-manifests.py"
)
validate_manifests = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate_manifests)

CANONICAL = {
    "tx_fee_mode": "paid_metered",
    "max_tx_chi": 200000,
    "max_block_chi": 3000000,
}


def test_rehearsal_can_validate_bundles_without_xian_cli(monkeypatch):
    monkeypatch.setitem(sys.modules, "xian_cli.models", None)
    checks = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(checks)

    checks.validate_contract_bundles()
    with pytest.raises(SystemExit, match="xian-cli must be installed"):
        checks.validate_network_manifests()


def _manifest_with(tmp_path: Path, fee_policy) -> Path:
    manifest = json.loads((ROOT / "networks" / "local" / "manifest.json").read_text())
    if fee_policy is None:
        manifest.pop("fee_policy", None)
    else:
        manifest["fee_policy"] = fee_policy
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path


@pytest.mark.parametrize("network", ["local", "mainnet"])
def test_bundled_networks_pin_the_launch_fee_policy(network):
    path = ROOT / "networks" / network / "manifest.json"
    assert json.loads(path.read_text())["fee_policy"] == CANONICAL


def test_a_canonical_pinned_fee_policy_is_accepted(tmp_path):
    path = _manifest_with(tmp_path, CANONICAL)
    validate_manifests.validate_pinned_fee_policy(path, read_network_manifest(path))


@pytest.mark.parametrize(
    "fee_policy",
    (
        None,
        {"tx_fee_mode": "paid_metered"},
        {"tx_fee_mode": "paid_metered", "max_tx_chi": 1},
    ),
)
def test_a_missing_or_non_canonical_fee_policy_is_rejected(tmp_path, fee_policy):
    path = _manifest_with(tmp_path, fee_policy)
    with pytest.raises(SystemExit, match="must pin the canonical fee_policy"):
        validate_manifests.validate_pinned_fee_policy(path, read_network_manifest(path))


def _local_manifest(tmp_path: Path, **changes) -> tuple[Path, dict]:
    manifest = (
        json.loads((ROOT / "networks" / "local" / "manifest.json").read_text())
        | changes
    )
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path, read_network_manifest(path)


def _built_genesis_sha256(manifest: dict, contracts_dir: Path = ROOT / "contracts") -> str:
    from xian.genesis_builder import build_bundle_network_genesis
    from xian.node_setup import genesis_sha256

    return genesis_sha256(
        build_bundle_network_genesis(
            chain_id=manifest["chain_id"],
            network=manifest["genesis"]["bundle"],
            contracts_dir=contracts_dir,
            genesis_time=manifest["genesis"]["genesis_time"],
            runtime_features=manifest.get("runtime_features"),
            fee_policy=manifest["fee_policy"],
        )
    )


def test_a_pinned_genesis_sha256_must_be_the_genesis_the_bundle_builds(tmp_path):
    _, unpinned = _local_manifest(tmp_path)
    path, pinned = _local_manifest(
        tmp_path, genesis_sha256=_built_genesis_sha256(unpinned)
    )
    validate_manifests.validate_pinned_genesis(path, pinned)

    path, stale = _local_manifest(tmp_path, genesis_sha256="0" * 64)
    with pytest.raises(SystemExit, match="genesis_sha256 mismatch"):
        validate_manifests.validate_pinned_genesis(path, stale)


def _mainnet_build(**changes) -> dict:
    manifest = json.loads((ROOT / "networks" / "mainnet" / "manifest.json").read_text())
    return manifest["genesis_build"] | changes


def test_a_draft_mainnet_lists_the_genesis_pin_as_a_finalization_item(tmp_path):
    path, draft = _local_manifest(tmp_path, genesis_build=_mainnet_build())
    validate_manifests.validate_mainnet_genesis_pin(path, draft)

    items = [
        item
        for item in _mainnet_build()["finalization_required"]
        if "genesis_sha256" not in item
    ]
    path, forgotten = _local_manifest(
        tmp_path, genesis_build=_mainnet_build(finalization_required=items)
    )
    with pytest.raises(SystemExit, match="finalization item"):
        validate_manifests.validate_mainnet_genesis_pin(path, forgotten)


def test_a_final_mainnet_must_pin_genesis_sha256(tmp_path):
    path, final = _local_manifest(
        tmp_path, genesis_build=_mainnet_build(status="final")
    )
    with pytest.raises(SystemExit, match="must pin genesis_sha256"):
        validate_manifests.validate_mainnet_genesis_pin(path, final)

    path, pinned = _local_manifest(
        tmp_path, genesis_build=_mainnet_build(status="final"), genesis_sha256="ab" * 32
    )
    validate_manifests.validate_mainnet_genesis_pin(path, pinned)


def _canonical(tmp_path: Path, network: str, **changes) -> tuple[Path, dict]:
    network_dir = shutil.copytree(ROOT / "networks" / network, tmp_path / network)
    path = network_dir / "manifest.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | changes))
    return path, read_network_manifest(path)


@pytest.mark.parametrize("network", ["mainnet"])
def test_canonical_networks_pass_their_rules(network):
    path = ROOT / "networks" / network / "manifest.json"
    validate_manifests.CANONICAL_NETWORK_RULES[network](
        path, read_network_manifest(path)
    )


def test_canonical_manifest_name_matches_its_network_directory(tmp_path, monkeypatch):
    _canonical(tmp_path / "networks", "mainnet", name="mainnet-rehearsal")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)

    with pytest.raises(SystemExit, match="manifest name must match its network directory"):
        validate_manifests.validate_network_manifests()


@pytest.mark.parametrize(
    ("network", "changes", "message"),
    [
        (
            "mainnet",
            {"genesis": {"kind": "bundle", "bundle": "mainnet", "genesis_time": None}},
            "must pin genesis_time",
        ),
        (
            "mainnet",
            {"node_release_manifest": None},
            "must embed node release provenance",
        ),
        ("mainnet", {"chain_id": "xian-mainnet-2"}, "chain_id must be xian-mainnet-1"),
        (
            "mainnet",
            {"genesis": {"kind": "bundle", "bundle": "local", "genesis_time": "x"}},
            "derive genesis from the mainnet bundle",
        ),
    ],
)
def test_canonical_network_rules_reject_a_broken_manifest(
    tmp_path, network, changes, message
):
    path, manifest = _canonical(tmp_path, network, **changes)
    with pytest.raises(SystemExit, match=message):
        validate_manifests.CANONICAL_NETWORK_RULES[network](path, manifest)


def test_the_checked_in_network_manifests_pass(capsys):
    validate_manifests.validate_network_manifests()

    validated = capsys.readouterr().out.splitlines()
    assert validated == [
        f"validated networks/{name}/manifest.json"
        for name in ("local", "mainnet")
    ]


@pytest.mark.parametrize("network", ["mainnet"])
def test_unreleased_network_recipes_do_not_claim_registry_image_provenance(network):
    path = ROOT / "networks" / network / "manifest.json"
    raw = json.loads(path.read_text())
    manifest = read_network_manifest(path)
    assert manifest["genesis_build"]["status"] == "draft-rehearsal"
    assert manifest["node_image_mode"] == "local_build"
    assert manifest["node_integrated_image"] is None
    release = manifest["node_release_manifest"]
    assert release["schema_version"] == 2
    assert release["consensus"] == {"engine": "malachite"}
    assert release["images"] == {"integrated": "xian-node-malachite"}
    assert release == raw["node_release_manifest"]


def test_canonical_validation_detects_a_reader_that_drops_the_cargo_lock_pin(tmp_path):
    path, normalized = _canonical(tmp_path, "mainnet")
    normalized["node_release_manifest"]["build"].pop("malachite_cargo_lock_sha256")

    with pytest.raises(SystemExit, match="did not preserve.*release recipe"):
        validate_manifests.CANONICAL_NETWORK_RULES["mainnet"](path, normalized)


@pytest.mark.parametrize("network", ["mainnet"])
def test_a_draft_network_uses_local_builds_until_release_inputs_are_final(
    tmp_path, network
):
    path, draft = _canonical(tmp_path, network)
    validate_manifests.CANONICAL_NETWORK_RULES[network](path, draft)

    draft.update(
        node_image_mode="registry",
        node_integrated_image="ghcr.io/example/node@sha256:" + "a" * 64,
    )
    with pytest.raises(SystemExit, match="draft.*local_build"):
        validate_manifests.CANONICAL_NETWORK_RULES[network](path, draft)


@pytest.mark.parametrize("network", ["mainnet"])
def test_draft_release_finalization_cannot_omit_release_and_image_pins(
    tmp_path, network
):
    path, draft = _canonical(tmp_path, network)
    draft["genesis_build"]["finalization_required"] = [
        item
        for item in draft["genesis_build"]["finalization_required"]
        if "node_release_manifest" not in item
    ]
    with pytest.raises(SystemExit, match="release and image finalization"):
        validate_manifests.CANONICAL_NETWORK_RULES[network](path, draft)


@pytest.mark.parametrize(
    ("contract", "changes", "message"),
    [
        ("validators", {"genesis_nodes": ["ab" * 32]}, "one accepted bootstrap validator"),
        ("governance", {"approval_threshold_denominator": 2}, "1/1 thresholds"),
        ("governance", {"emergency_threshold_denominator": 2}, "1/1 thresholds"),
    ],
)
def test_only_the_draft_has_the_bootstrap_validator_and_its_thresholds(
    tmp_path, monkeypatch, contract, changes, message
):
    path, manifest = _canonical(tmp_path / "networks", "mainnet")
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    rules = validate_manifests.CANONICAL_NETWORK_RULES["mainnet"]
    rules(path, manifest)
    bundle_path = contracts / "contracts_mainnet.json"
    bundle = json.loads(bundle_path.read_text())
    [args] = [row["constructor_args"] for row in bundle["contracts"] if row["name"] == contract]
    args.update(changes)
    bundle_path.write_text(json.dumps(bundle))
    with pytest.raises(SystemExit, match=message):
        rules(path, manifest)
    manifest["genesis_build"]["status"] = "final"
    manifest.update(
        genesis_sha256="ab" * 32,
        node_image_mode="registry",
        node_integrated_image="ghcr.io/example/node@sha256:" + "a" * 64,
    )
    rules(path, manifest)


@pytest.mark.parametrize(
    "identity",
    [{"schema_version": 1}, {"consensus": {"engine": "unknown"}}],
)
def test_canonical_mainnet_requires_malachite_release_provenance(tmp_path, identity):
    path, draft = _canonical(tmp_path, "mainnet")
    draft["node_release_manifest"].update(identity)
    with pytest.raises(SystemExit, match="must pin a schema 2 Malachite release recipe"):
        validate_manifests.CANONICAL_NETWORK_RULES["mainnet"](path, draft)


@pytest.mark.parametrize("network", ["mainnet"])
def test_final_networks_require_registry_images_with_immutable_digests(
    tmp_path, network
):
    path, final = _canonical(tmp_path, network)
    final["genesis_build"]["status"] = "final"
    final["genesis_sha256"] = "ab" * 32
    with pytest.raises(SystemExit, match="published registry images"):
        validate_manifests.CANONICAL_NETWORK_RULES[network](path, final)

    final.update(
        node_image_mode="registry",
        node_integrated_image="ghcr.io/example/node@sha256:" + "a" * 64,
    )
    validate_manifests.CANONICAL_NETWORK_RULES[network](path, final)
    final["node_integrated_image"] = "ghcr.io/example/node:latest"
    with pytest.raises(SystemExit, match="immutable image digest"):
        validate_manifests.CANONICAL_NETWORK_RULES[network](path, final)
    final["node_integrated_image"] = None
    with pytest.raises(SystemExit, match="requires node_integrated_image"):
        validate_manifests.CANONICAL_NETWORK_RULES[network](path, final)


@pytest.mark.parametrize("mode", ["missing", "late"])
def test_canonical_validator_bundle_requires_its_coordinator_before_membership(mode):
    payload = json.loads((ROOT / "contracts" / "contracts_local.json").read_text())
    contracts = payload["contracts"]
    coordinator = next(
        item for item in contracts if item["name"] == "validator_penalties"
    )
    contracts.remove(coordinator)
    if mode == "late":
        contracts.append(coordinator)
    with pytest.raises(SystemExit, match="penalty coordinator"):
        validate_manifests.validate_validator_coordinator(
            contracts, bundle_path=Path("local.json")
        )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"genesis_powers": {"validator": True}}, "genesis_powers must be positive integers"),
        ({"genesis_powers": {"validator": 0}}, "genesis_powers must be positive integers"),
        (
            {"genesis_reward_keys": {"validator": ""}},
            "genesis_reward_keys values must be non-empty strings",
        ),
    ],
)
def test_canonical_genesis_key_maps_reject_invalid_values(changes, message):
    constructor_args = {
        "genesis_powers": {"validator": 1},
        "genesis_reward_keys": {"validator": "validator"},
    } | changes

    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_explicit_genesis_key_maps(
            label="canonical mainnet",
            constructor_args=constructor_args,
            genesis_nodes=["validator"],
            bundle_path=Path("mainnet.json"),
        )


@pytest.mark.parametrize("value", [True, 0])
@pytest.mark.parametrize(
    ("key", "message"),
    [
        ("approval_threshold_numerator", "approval threshold"),
        ("approval_threshold_denominator", "approval threshold"),
        ("emergency_threshold_numerator", "emergency threshold"),
        ("emergency_threshold_denominator", "emergency threshold"),
        ("proposal_expiry_days", "proposal_expiry_days must be a positive integer"),
        ("min_patch_delay_blocks", "min_patch_delay_blocks must be a positive integer"),
        (
            "emergency_patch_delay_blocks",
            "emergency_patch_delay_blocks must be a positive integer",
        ),
    ],
)
def test_canonical_governance_numeric_parameters_must_be_positive_integers(key, message, value):
    bundle_path = ROOT / "contracts" / "contracts_mainnet.json"
    contracts = json.loads(bundle_path.read_text())["contracts"]
    governance = validate_manifests.find_contract(
        contracts, "governance", bundle_path=bundle_path
    )
    governance["constructor_args"][key] = value

    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_governance_config(
            label="canonical mainnet", contracts=contracts, bundle_path=bundle_path
        )


@pytest.mark.parametrize(
    ("approval", "emergency", "message"),
    [
        ((4, 5), (4, 5), None),
        ((67, 100), (1, 1), None),
        ((2, 3), (1, 1), "approval threshold must be more than two thirds"),
        ((1, 5), (1, 1), "approval threshold must be more than two thirds"),
        ((4, 5), (3, 4), "emergency threshold must not be below the approval threshold"),
    ],
)
def test_mainnet_changes_need_a_consensus_quorum(approval, emergency, message):
    bundle_path = ROOT / "contracts" / "contracts_mainnet.json"
    contracts = json.loads(bundle_path.read_text())["contracts"]
    governance = validate_manifests.find_contract(
        contracts, "governance", bundle_path=bundle_path
    )
    for level, ratio in (("approval", approval), ("emergency", emergency)):
        for part, value in zip(("numerator", "denominator"), ratio, strict=True):
            governance["constructor_args"][f"{level}_threshold_{part}"] = value

    def validate():
        validate_manifests.validate_governance_config(
            label="canonical mainnet", contracts=contracts, bundle_path=bundle_path
        )

    if message is None:
        return validate()
    with pytest.raises(SystemExit, match=message):
        validate()


@pytest.mark.parametrize(
    ("key", "value"), [("activation_delay_epochs", True), ("manual_override_enabled", 1)]
)
def test_canonical_validator_policy_checks_the_json_type(tmp_path, monkeypatch, key, value):
    contracts_dir = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    bundle_path = contracts_dir / "contracts_mainnet.json"
    bundle = json.loads(bundle_path.read_text())
    validators = validate_manifests.find_contract(
        bundle["contracts"], "validators", bundle_path=bundle_path
    )
    validators["constructor_args"][key] = value
    bundle_path.write_text(json.dumps(bundle))
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)

    with pytest.raises(SystemExit, match=f"validators {key} must be"):
        validate_manifests.validate_contract_bundles()


def test_canonical_policy_accepts_minimum_integer_power_and_durations():
    bundle_path = ROOT / "contracts" / "contracts_mainnet.json"
    contracts = json.loads(bundle_path.read_text())["contracts"]
    validate_manifests.validate_explicit_genesis_key_maps(
        label="canonical mainnet",
        constructor_args={
            "genesis_powers": {"validator": 1},
            "genesis_reward_keys": {"validator": "validator"},
        },
        genesis_nodes=["validator"],
        bundle_path=bundle_path,
    )
    governance = validate_manifests.find_contract(
        contracts, "governance", bundle_path=bundle_path
    )
    governance["constructor_args"].update(
        proposal_expiry_days=1, min_patch_delay_blocks=1, emergency_patch_delay_blocks=1
    )

    validate_manifests.validate_governance_config(
        label="canonical mainnet", contracts=contracts, bundle_path=bundle_path
    )


@pytest.mark.parametrize(
    ("original", "replacement", "message"),
    [
        (
            "balances[account] = amount",
            'balances["other" if account == "dao" else account] = amount',
            "XIAN balances",
        ),
        (
            'metadata["total_supply"] = total_supply',
            'metadata["total_supply"] = total_supply + 1',
            "XIAN supply",
        ),
    ],
)
def test_mainnet_reconciles_rendered_state_with_allocations(
    tmp_path, monkeypatch, original, replacement, message
):
    _canonical(tmp_path / "networks", "mainnet")
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    source = contracts / "currency.s.py"
    source.write_text(source.read_text().replace(original, replacement))
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)

    validate_manifests.validate_contract_bundles()
    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_network_manifests()


def _move_from_dao(contracts, account, amount):
    """Give `account` a part of the XIAN that the draft allocates to the DAO."""
    path = contracts / "contracts_mainnet.json"
    bundle = json.loads(path.read_text())
    currency = next(item for item in bundle["contracts"] if item["name"] == "currency")
    balances = currency["constructor_args"]["initial_balances"]
    balances["dao"] = str(Decimal(balances["dao"]) - Decimal(amount))
    balances[account] = amount
    path.write_text(json.dumps(bundle))
    allocation_path = contracts / "mainnet_allocations.json"
    allocation = json.loads(allocation_path.read_text())
    allocation["currency"]["balances"] = balances
    allocation_path.write_text(json.dumps(allocation))


def test_final_genesis_cannot_fund_an_undeployed_contract(tmp_path, monkeypatch):
    path, manifest = _canonical(tmp_path, "mainnet")
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    _move_from_dao(contracts, "team_lock", "66666666.60")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    manifest["genesis_sha256"] = _built_genesis_sha256(manifest, contracts)
    validate_manifests.validate_pinned_genesis(path, manifest)
    manifest["genesis_build"]["status"] = "final"
    with pytest.raises(SystemExit, match="undeployed.*team_lock"):
        validate_manifests.validate_pinned_genesis(path, manifest)


def test_deployed_treasury_account_and_zero_balance_are_valid_holders():
    entries = [
        {"key": "currency.metadata:total_supply", "value": 15},
        {"key": "currency.balances:" + "ab" * 32, "value": 10},
        {"key": "currency.balances:dao", "value": 5},
        {"key": "dao.__xian_ir_v1__", "value": "{}"},
        {"key": "currency.balances:empty", "value": 0},
    ]
    validate_manifests.validate_named_holders({"abci_genesis": {"genesis": entries}})


def test_draft_funds_only_deployed_contracts_and_lacks_only_the_strict_policy(tmp_path):
    path, manifest = _canonical(tmp_path, "mainnet")
    manifest["genesis_sha256"] = _built_genesis_sha256(manifest)
    validate_manifests.validate_pinned_genesis(path, manifest)
    manifest["genesis_build"]["status"] = "final"
    with pytest.raises(SystemExit, match="strict account policy v2"):
        validate_manifests.validate_pinned_genesis(path, manifest)


# The Ed25519 key of the invented seed 1.
_OLD = "4cb5abf6ad79fbf5abbccafcc269d85cd2651ed4b885b5869f241aedf0a5ba29"


def _final_genesis(changes):
    state = {
        "_accounts.policy": {"version": 2, "transition_chi": 50},
        "validators.__xian_ir_v1__": "{}",
        "validators.config:max_validators": 13,
        "validators.config:power_mode": "equal",
        "validators.config:min_self_bond": 100000,
        "validators.config:min_total_bond": 500000,
    }
    members = changes.get("validators.active_validators", ["alice", "bob"])
    state["validators.active_validators"] = members
    for member in members:
        state[f"validators.powers:{member}"] = 10
        state[f"validators.self_bond:{member}"] = 500000
        state[f"validators.total_delegated:{member}"] = 0
    state["currency.balances:validators"] = 500000 * len(members)
    state.update(changes)
    entries = [{"key": key, "value": value} for key, value in state.items()]
    return {"abci_genesis": {"genesis": entries}}


def test_final_mainnet_requires_version_two_of_the_registry():
    policy = {"version": 1, "transition_chi": 50, "enrollment_open": False}
    with pytest.raises(SystemExit, match="strict account policy v2"):
        validate_manifests.validate_final_mainnet_genesis(
            _final_genesis({"_accounts.policy": policy})
        )


@pytest.mark.parametrize("count", [1, 13])
def test_final_mainnet_accepts_funded_rosters_at_both_limits(count):
    genesis = _final_genesis({"validators.active_validators": [str(i) for i in range(count)]})
    validate_manifests.validate_final_mainnet_genesis(genesis)


def test_final_mainnet_reconciles_fractional_bonds_exactly():
    genesis = _final_genesis({
        "validators.self_bond:bob": {"__fixed__": "500000.1"},
        "currency.balances:validators": {"__fixed__": "1000000.1"},
    })
    validate_manifests.validate_final_mainnet_genesis(genesis)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"validators.active_validators": []}, "roster"),
        ({"validators.active_validators": ["alice", "alice"]}, "roster"),
        ({"validators.active_validators": list("abcdefghijklmn")}, "roster"),
        ({"validators.config:max_validators": 14}, "max_validators"),
        ({"validators.config:power_mode": "requested"}, "power_mode"),
        ({"validators.config:min_self_bond": 0}, "min_self_bond"),
        ({"validators.config:min_total_bond": 0}, "min_total_bond"),
        ({"validators.powers:bob": 12}, "power"),
        ({"validators.self_bond:alice": 0}, "min_self_bond"),
        ({"validators.self_bond:alice": 499999}, "min_total_bond"),
        ({"validators.total_delegated:bob": 1}, "delegated"),
        ({"validators.self_bond:charlie": 1}, "roster"),
        ({"currency.balances:validators": 999999}, "escrow"),
        ({"currency.balances:validators": 1000001}, "escrow"),
    ],
)
def test_final_mainnet_requires_a_funded_validator_roster(changes, message):
    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_final_mainnet_genesis(_final_genesis(changes))


def test_the_draft_starts_with_a_funded_validator_and_the_foundation():
    from xian.genesis_builder import build_bundle_network_genesis

    manifest = json.loads((ROOT / "networks" / "mainnet" / "manifest.json").read_text())
    genesis = build_bundle_network_genesis(
        chain_id=manifest["chain_id"],
        network="mainnet",
        genesis_time=manifest["genesis"]["genesis_time"],
        runtime_features=manifest.get("runtime_features"),
        fee_policy=manifest["fee_policy"],
        contracts_dir=ROOT / "contracts",
    )
    state = validate_manifests._genesis_state(genesis)
    [validator] = state["validators.active_validators"]
    assert state[f"validators.self_bond:{validator}"] == 500000
    assert state[f"validators.bonus_stake:{validator}"] == 500000
    validate_manifests._validate_genesis_roster(state)
    balances = {
        key.removeprefix("currency.balances:"): Decimal(str(value))
        for key, value in state.items()
        if key.startswith("currency.balances:")
    }
    assert balances == {"con_foundation": 1000000, "validators": 500000, "dao": 109611111}
    assert state["foundation.owner"] == "con_foundation"


def _launch_bundle(tmp_path, monkeypatch, change):
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    path = contracts / "contracts_mainnet.json"
    bundle = json.loads(path.read_text())
    args = {row["name"]: row["constructor_args"] for row in bundle["contracts"]}
    allocation_path = contracts / "mainnet_allocations.json"
    allocation = json.loads(allocation_path.read_text())
    change(args)
    allocation["currency"]["balances"] = args["currency"]["initial_balances"]
    allocation_path.write_text(json.dumps(allocation))
    path.write_text(json.dumps(bundle))


FIVE = {f"{n:02x}" * 32: 500000 for n in range(5)}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda args: None, None),
        (lambda args: args["validators"].update(genesis_bonuses=FIVE), None),
        (lambda args: args["validators"].update(genesis_bonuses=FIVE | {"ab" * 32: 500000}), "at most 5"),
        (lambda args: args["validators"].update(genesis_bonuses={"ab" * 32: 499999}), "exactly 500000"),
        (lambda args: args["foundation"].update(vk="ab" * 32), "must belong to con_foundation"),
        (lambda args: args["con_foundation"]["seats"].popitem(), "3 members"),
        (lambda args: args["con_foundation"]["seats"].update({"ab" * 32: 1}), "3 members"),
        (lambda args: args["con_foundation"].update(seats={"ab" * 32: 2, "cd" * 32: 1, "ef" * 32: 1}), "one vote each"),
        (lambda args: args["con_foundation"]["settings"].update(early_close=False), "must have the rules"),
        (lambda args: args["con_foundation"]["settings"].update(quorum_percent=30), "must have the rules"),
        (
            lambda args: args["currency"]["initial_balances"].update(con_foundation="1000001", dao="109611110"),
            "must start with 1000000",
        ),
        (lambda args: args["currency"]["initial_balances"].update(dao="109611110"), "not 111111111"),
    ],
)
def test_mainnet_gives_the_agreed_shares(tmp_path, monkeypatch, change, message):
    _launch_bundle(tmp_path, monkeypatch, change)
    if message is None:
        validate_manifests.validate_contract_bundles()
        return
    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_contract_bundles()


def test_the_foundation_source_must_be_what_the_factory_deploys(tmp_path, monkeypatch):
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    source = contracts / "con_foundation.s.py"
    source.write_text(source.read_text().replace("MIN_VOTING_SECONDS = 300", "MIN_VOTING_SECONDS = 3"))
    with pytest.raises(SystemExit, match="con_foundation.s.py differs"):
        validate_manifests.validate_product_contracts()


_MEMBER = "cd" * 32
_SEAT = "con_dao_power.units:seat-con_foundation:"


@pytest.mark.parametrize("placeholder", sorted(validate_manifests.MAINNET_PLACEHOLDERS))
def test_final_mainnet_refuses_the_people_of_the_draft(placeholder):
    from xian_py.account_master import MasterAccountTransitionDraft

    record = {
        f"_accounts.records:{name}": MasterAccountTransitionDraft(
            "xian-mainnet-1", name, 0
        ).active["record"]
        for name in (placeholder, _MEMBER)
    }
    validate_manifests.validate_final_mainnet_genesis(_final_genesis({_SEAT + _MEMBER: 1} | record))
    for changes in (
        {_SEAT + placeholder: 1},
        {"validators.active_validators": ["alice", placeholder]},
        {"validators.reward_keys:alice": placeholder},
        {"con_nameservice.manager": placeholder},
    ):
        with pytest.raises(SystemExit, match=f"placeholders.*{placeholder}"):
            validate_manifests.validate_final_mainnet_genesis(_final_genesis(changes | record))


def test_final_mainnet_needs_a_record_for_every_member_of_the_foundation():
    with pytest.raises(SystemExit, match=f"{_MEMBER} lacks a custody record"):
        validate_manifests.validate_final_mainnet_genesis(_final_genesis({_SEAT + _MEMBER: 1}))


@pytest.mark.parametrize(
    "role",
    ["foundation.owner", "con_nameservice.manager", "con_pairs.owner"],
)
def test_strict_genesis_requires_custody_of_every_role(role):
    genesis = _final_genesis({role: "ab" * 32})
    with pytest.raises(SystemExit, match=role):
        validate_manifests.validate_final_mainnet_genesis(genesis)
    validate_manifests.validate_final_mainnet_genesis(_final_genesis({role: "validators"}))


def test_funded_strict_bundle_packages_the_verified_genesis(tmp_path, monkeypatch):
    from xian_accounts import hybrid
    from xian_cli.cli import main
    from xian_py.account_master import MasterAccountTransitionDraft

    path, manifest = _canonical(tmp_path / "networks", "mainnet")
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    bundle_path = contracts / "contracts_mainnet.json"
    bundle = json.loads(bundle_path.read_text())
    args = {row["name"]: row["constructor_args"] for row in bundle["contracts"]}
    roster = args["validators"]
    operator, second, *members = (f"{n}{n}" * 32 for n in range(1, 6))
    operators = [operator, second]
    roster["genesis_bonuses"] = dict.fromkeys(operators, 500000)
    args["con_foundation"]["seats"] = dict.fromkeys(members, 1)
    args["con_nameservice"]["manager_account"] = args["con_pairs"]["owner_account"] = "con_foundation"
    roster["genesis_nodes"] = operators
    roster["genesis_powers"] = dict.fromkeys(operators, 10)
    roster["genesis_reward_keys"] = {name: name for name in operators}
    roster["genesis_self_bonds"] = dict.fromkeys(operators, 500000)
    roster["genesis_consensus_keys"] = {
        name: hybrid.backend().generate_keypair()[0].hex() for name in operators
    }
    args["governance"] |= {
        "approval_threshold_numerator": 4,
        "approval_threshold_denominator": 5,
    }
    recipient = "ab" * 32
    balances = args["currency"]["initial_balances"]
    balances["dao"] = "33333333.30"
    balances[recipient] = "66666666.60"
    balances[operator] = "9111111.10"
    balances["validators"] = "1000000"
    allocation_path = contracts / "mainnet_allocations.json"
    allocation = json.loads(allocation_path.read_text())
    allocation["currency"]["balances"] = balances
    allocation_path.write_text(json.dumps(allocation))

    records = {
        address: MasterAccountTransitionDraft(manifest["chain_id"], address, 0).active["record"]
        for address in (*operators, *members, recipient)
    }
    bundle["account_registry"] = {
        "policy": {"version": 2, "transition_chi": 4096},
        "records": records,
    }
    bundle_path.write_text(json.dumps(bundle))
    validate_manifests.validate_contract_bundles()
    manifest["genesis_sha256"] = _built_genesis_sha256(manifest, contracts)
    manifest["genesis_build"]["status"] = "final"
    validate_manifests.validate_pinned_genesis(path, manifest)

    output = tmp_path / "operator"
    assert main([
        "network", "package-operator-bundle", "mainnet", "--base-dir", str(tmp_path),
        "--configs-dir", str(tmp_path), "--output", str(output),
    ]) == 0
    packaged = output / "networks" / "mainnet" / "genesis.json"

    assert hashlib.sha256(packaged.read_bytes()).hexdigest() == manifest["genesis_sha256"]
    state = validate_manifests._genesis_state(json.loads(packaged.read_text()))
    assert state["_accounts.policy"] == bundle["account_registry"]["policy"]
    for address, record in records.items():
        assert state[f"_accounts.records:{address}"] == record


@pytest.mark.parametrize(
    ("network", "field"),
    [
        ("local", "vk"),
        ("local-matrict", "token_metadata"),
        ("mainnet", "local_founder_account"),
        ("local", "local_founder_account"),
        ("local-matrict", "initial_balances"),
    ],
)
def test_currency_bundle_requires_explicit_allocations(
    tmp_path, monkeypatch, network, field
):
    directory = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    path = directory / f"contracts_{network}.json"
    bundle = json.loads(path.read_text())
    currency = validate_manifests.find_contract(
        bundle["contracts"], "currency", bundle_path=path
    )
    if field == "local_founder_account":
        currency[field] = "ab" * 32
    else:
        currency["constructor_args"][field] = {}
    path.write_text(json.dumps(bundle))
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    with pytest.raises(SystemExit, match="currency"):
        validate_manifests.validate_contract_bundles()


GOVERNANCE_UPGRADE_TIMES = {
    "local": (40, 20, 20),
    "local-matrict": (40, 20, 20),
    "mainnet": (1_209_600, 86_400, 10_000),
}
GENESIS_SCHEDULE_TIMING = {
    "local": {"min_lead_blocks": 20, "cancel_cutoff_blocks": 5},
    "local-matrict": {"min_lead_blocks": 20, "cancel_cutoff_blocks": 5},
    "mainnet": {"min_lead_blocks": 10_000, "cancel_cutoff_blocks": 1_000},
}


@pytest.mark.parametrize("network", sorted(GENESIS_SCHEDULE_TIMING))
def test_bundles_pin_the_genesis_schedule_timing_and_governance_lead_times(network):
    bundle_path = ROOT / "contracts" / f"contracts_{network}.json"
    bundle = json.loads(bundle_path.read_text())
    assert bundle["execution_schedule"] == GENESIS_SCHEDULE_TIMING[network]
    governance = validate_manifests.find_contract(
        bundle["contracts"], "governance", bundle_path=bundle_path
    )["constructor_args"]
    assert (
        governance["min_upgrade_delay_blocks"],
        governance["emergency_upgrade_delay_blocks"],
        governance["upgrade_lead_floor_blocks"],
    ) == GOVERNANCE_UPGRADE_TIMES[network]


def _broken_bundle(tmp_path, monkeypatch, network, change):
    directory = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    path = directory / f"contracts_{network}.json"
    bundle = json.loads(path.read_text())
    change(bundle)
    path.write_text(json.dumps(bundle))
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)


def _governance_args(bundle):
    return next(c for c in bundle["contracts"] if c["name"] == "governance")[
        "constructor_args"
    ]


@pytest.mark.parametrize(
    ("schedule", "message"),
    [
        (None, "must pin execution_schedule"),
        ({"min_lead_blocks": 20}, "must pin execution_schedule"),
        ({"min_lead_blocks": 20, "cancel_cutoff_blocks": 20}, "must pin execution_schedule"),
        ({"min_lead_blocks": 20, "cancel_cutoff_blocks": True}, "must pin execution_schedule"),
        (
            {"min_lead_blocks": 20, "cancel_cutoff_blocks": 5, "version": 1},
            "must pin execution_schedule",
        ),
    ],
)
def test_bundle_execution_schedule_timing_is_validated(
    tmp_path, monkeypatch, schedule, message
):
    def change(bundle):
        if schedule is None:
            bundle.pop("execution_schedule")
        else:
            bundle["execution_schedule"] = schedule

    _broken_bundle(tmp_path, monkeypatch, "local", change)
    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_contract_bundles()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"upgrade_lead_floor_blocks": None}, "must pin a positive upgrade_lead_floor_blocks"),
        ({"min_upgrade_delay_blocks": True}, "must pin a positive min_upgrade_delay_blocks"),
        ({"upgrade_lead_floor_blocks": 21}, "must equal the genesis min_lead_blocks"),
        ({"emergency_upgrade_delay_blocks": 41}, "lead times must not decrease"),
    ],
)
def test_governance_upgrade_lead_times_follow_the_genesis_schedule(
    tmp_path, monkeypatch, changes, message
):
    def change(bundle):
        args = _governance_args(bundle)
        for key, value in changes.items():
            if value is None:
                args.pop(key)
            else:
                args[key] = value

    _broken_bundle(tmp_path, monkeypatch, "local-matrict", change)
    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_contract_bundles()


@pytest.mark.parametrize("network", ["local", "mainnet"])
def test_manifests_declare_the_genesis_schedule_timing_and_replay_floor(network):
    raw = json.loads((ROOT / "networks" / network / "manifest.json").read_text())
    assert raw["replay_floor"] is None
    assert raw["execution_schedule"] == GENESIS_SCHEDULE_TIMING[network]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"execution_schedule": {"min_lead_blocks": 10_000, "cancel_cutoff_blocks": 1_000}},
            "execution_schedule must match the genesis",
        ),
        ({"execution_schedule": None}, "execution_schedule must match the genesis"),
    ],
)
def test_manifest_execution_schedule_must_match_the_genesis_schedule(
    tmp_path, changes, message
):
    path, manifest = _local_manifest(tmp_path, **changes)
    with pytest.raises(SystemExit, match=message):
        validate_manifests.validate_execution_schedule(path, manifest)


def test_manifest_must_declare_its_replay_floor(tmp_path):
    path, _ = _local_manifest(tmp_path)
    raw = json.loads(path.read_text())
    raw.pop("replay_floor")
    path.write_text(json.dumps(raw))
    with pytest.raises(SystemExit, match="must declare replay_floor"):
        validate_manifests.validate_execution_schedule(path, read_network_manifest(path))


@pytest.mark.parametrize("schedule", [None, {"min_lead_blocks": 20, "cancel_cutoff_blocks": 4}])
def test_rendered_genesis_schedule_must_match_the_manifest(tmp_path, schedule):
    path, manifest = _local_manifest(tmp_path)
    rows = [] if schedule is None else [{"key": "__execution_policy", "value": schedule}]
    genesis = {"abci_genesis": {"genesis": rows}}
    with pytest.raises(SystemExit, match="must match the genesis schedule"):
        validate_manifests.validate_rendered_execution_schedule(path, manifest, genesis)

    rows = [{"key": "__execution_policy", "value": manifest["execution_schedule"]}]
    validate_manifests.validate_rendered_execution_schedule(
        path, manifest, {"abci_genesis": {"genesis": rows}}
    )


@pytest.mark.parametrize("amount", [None, 8, {"__fixed__": "8.191999999999999999999999999999"}])
def test_final_mainnet_refuses_a_listed_address_that_cannot_pay_its_upgrade(amount):
    changes = {
        "_accounts.policy": {"version": 2, "transition_chi": 4096, "enrollment_open": True},
        "chi_cost.S:value": 500,
        "_accounts.legacy:" + _OLD: True,
    }
    if amount is not None:
        changes["currency.balances:" + _OLD] = amount
    with pytest.raises(SystemExit, match=f"{_OLD} cannot pay its upgrade"):
        validate_manifests.validate_final_mainnet_genesis(_final_genesis(changes))
    changes["currency.balances:" + _OLD] = {"__fixed__": "8.192"}
    validate_manifests.validate_final_mainnet_genesis(_final_genesis(changes))


def test_the_bundle_must_carry_the_generated_account_registry(tmp_path, monkeypatch):
    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", tmp_path)
    registry = {"policy": {"version": 2, "transition_chi": 4096}, "records": {}, "legacy": []}
    (contracts / "mainnet_account_registry.json").write_text(json.dumps(registry))
    with pytest.raises(SystemExit, match="mainnet_account_registry.json"):
        validate_manifests.validate_contract_bundles()
    path = contracts / "contracts_mainnet.json"
    bundle = json.loads(path.read_text())
    bundle["account_registry"] = json.loads(json.dumps(registry, sort_keys=True))
    path.write_text(json.dumps(bundle))
    validate_manifests.validate_contract_bundles()
    bundle["account_registry"]["policy"]["transition_chi"] = 4096.0
    path.write_text(json.dumps(bundle))
    with pytest.raises(SystemExit, match="mainnet_account_registry.json"):
        validate_manifests.validate_contract_bundles()
