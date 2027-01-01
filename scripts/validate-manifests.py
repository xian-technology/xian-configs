#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

from foundation_contract import FOUNDATION as FOUNDATION_SOURCE
from foundation_contract import foundation_source
from generate_token_factory_artifacts import verify_token_factory_artifacts
from launch_checksums import CUTOVER, GENESIS_INPUTS
from launch_files import read_launch_files
from mainnet_allocations import (
    ACCOUNT_KEY,
    BONUS,
    FOUNDATION,
    FOUNDATION_BALANCE,
    MAX_BONUSES,
    load_allocation_balances,
    read_unique_json,
    require_supply,
    same_json,
)
from xian.account_registry import LEGACY_PREFIX, RECORD_PREFIX, validate_account_genesis
from xian.genesis_builder import build_bundle_network_genesis
from xian.node_setup import genesis_sha256
from xian_runtime_types.decimal import ContractingDecimal, canonical_fixed
from xian_runtime_types.numeric_wire import decode_wire_numbers

REPO_ROOT = Path(__file__).resolve().parents[1]
ACTIVE_BUNDLE_NAMES = ("local", "local-matrict", "mainnet")
REQUIRED_VALIDATORS_CONSTRUCTOR_ARGS = (
    "genesis_nodes",
    "genesis_registration_fee",
    "default_node_power",
    "selection_mode",
    "max_validators",
    "power_mode",
    "rebalance_interval",
    "activation_delay_epochs",
    "unbonding_period_days",
    "min_self_bond",
    "min_total_bond",
    "max_commission_bps",
    "max_active_set_churn",
    "min_bond_margin_bps",
    "manual_override_enabled",
    "slash_destination",
    "duplicate_vote_slash_bps",
    "duplicate_vote_jail",
    "max_new_power_bps",
    "downtime_jail_blocks",
    "downtime_slash_bps",
    "downtime_unjail_cooldown_hours",
)
CANONICAL_MAINNET_CHAIN_ID = "xian-mainnet-1"
CANONICAL_MAINNET_BOOTSTRAP_VALIDATOR = (
    "7fa496ca2438e487cc45a8a27fd95b2efe373223f7b72868fbab205d686be48e"
)
MAINNET_ROSTER_POLICY = {
    "max_validators": 13,
    "power_mode": "equal",
    "min_self_bond": 100000,
    "min_total_bond": 500000,
}
MAINNET_EQUAL_POWER = 10
FOUNDATION_MEMBERS = 3
FOUNDATION_SEAT_PREFIX = f"con_dao_power.units:seat-{FOUNDATION}:"
# Two of three votes for a payment end the vote, and it can run at once.
FOUNDATION_RULES = {
    "voting_seconds": 604800,
    "delay_seconds": 0,
    "quorum_percent": 60,
    "quorum_votes": 0,
    "approval_percent": 60,
    "proposal_votes": 0,
    "early_close": True,
}
# The people of the draft. The three members are the keys of the seeds 1, 2 and 3
# (one byte, repeated), so everybody can sign for them.
MAINNET_PLACEHOLDERS = {
    CANONICAL_MAINNET_BOOTSTRAP_VALIDATOR,
    "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c",
    "8139770ea87d175f56a35466c34c7ecccb8d8a91b4ee37a25df60f5b8fc9b394",
    "ed4928c628d1c2c6eae90338905995612959273a5c63f93636c14614ac8737d1",
}
RELEASE_FINALIZATION_ITEM = (
    "refresh node_release_manifest and image pins from the stable release train"
)
REQUIRED_GOVERNANCE_CONSTRUCTOR_ARGS = (
    "membership_contract_name",
    "approval_threshold_numerator",
    "approval_threshold_denominator",
    "proposal_expiry_days",
    "min_patch_delay_blocks",
    "emergency_threshold_numerator",
    "emergency_threshold_denominator",
    "emergency_patch_delay_blocks",
    "min_upgrade_delay_blocks",
    "emergency_upgrade_delay_blocks",
    "upgrade_lead_floor_blocks",
)
EXECUTION_SCHEDULE_TIMING_KEYS = ("min_lead_blocks", "cancel_cutoff_blocks")
# Governance's protocol-upgrade delays, normal before emergency before floor.
UPGRADE_LEAD_TIME_KEYS = (
    "min_upgrade_delay_blocks",
    "emergency_upgrade_delay_blocks",
    "upgrade_lead_floor_blocks",
)
EXECUTION_POLICY_KEY = "__execution_policy"
# Who can manage a contract that genesis deploys.
GENESIS_ROLES = (
    "foundation.owner",
    "con_nameservice.manager",
    "con_pairs.owner",
)


def find_contract(
    contracts: list[dict],
    name: str,
    *,
    bundle_path: Path,
) -> dict:
    contract = next(
        (
            contract
            for contract in contracts
            if isinstance(contract, dict) and contract.get("name") == name
        ),
        None,
    )
    if contract is None:
        raise SystemExit(f"contract bundle missing {name} contract in {bundle_path}")
    return contract


def load_mainnet_allocations() -> dict[str, str]:
    allocation_path = REPO_ROOT / "contracts" / "mainnet_allocations.json"
    try:
        balances = load_allocation_balances(allocation_path)
        require_supply(balances)
        return balances
    except ValueError as exc:
        raise SystemExit(f"invalid mainnet allocation: {exc}") from exc


def _is_positive_integer(value: object) -> bool:
    return type(value) is int and value > 0


def validate_explicit_genesis_key_maps(
    *,
    label: str,
    constructor_args: dict,
    genesis_nodes: list[str],
    bundle_path: Path,
) -> None:
    genesis_powers = constructor_args.get("genesis_powers")
    if not isinstance(genesis_powers, dict):
        raise SystemExit(
            f"{label} must define explicit genesis_powers in {bundle_path}"
        )
    if sorted(genesis_powers) != sorted(genesis_nodes):
        raise SystemExit(
            f"{label} genesis_powers keys must match genesis_nodes exactly in {bundle_path}"
        )
    if any(not _is_positive_integer(power) for power in genesis_powers.values()):
        raise SystemExit(
            f"{label} genesis_powers must be positive integers in {bundle_path}"
        )

    genesis_reward_keys = constructor_args.get("genesis_reward_keys")
    if not isinstance(genesis_reward_keys, dict):
        raise SystemExit(
            f"{label} must define explicit genesis_reward_keys in {bundle_path}"
        )
    if sorted(genesis_reward_keys) != sorted(genesis_nodes):
        raise SystemExit(
            f"{label} genesis_reward_keys keys must match genesis_nodes exactly in {bundle_path}"
        )
    if any(
        not isinstance(reward_key, str) or not reward_key
        for reward_key in genesis_reward_keys.values()
    ):
        raise SystemExit(
            f"{label} genesis_reward_keys values must be non-empty strings in {bundle_path}"
        )


def genesis_amount(value, label: str) -> Fraction:
    try:
        amount = value if isinstance(value, ContractingDecimal) else decode_wire_numbers(value)
        if type(amount) is int or isinstance(amount, ContractingDecimal):
            return Fraction(canonical_fixed(amount))
    except (TypeError, ValueError, OverflowError):
        pass
    raise SystemExit(f"{label} must be an integer or a canonical fixed decimal")


def validate_rewards_config(
    *,
    label: str,
    contracts: list[dict],
    bundle_path: Path,
) -> None:
    rewards_contract = find_contract(contracts, "rewards", bundle_path=bundle_path)
    rewards_args = rewards_contract.get("constructor_args")
    if not isinstance(rewards_args, dict):
        raise SystemExit(f"{label} must pin rewards constructor_args in {bundle_path}")
    reward_split = rewards_args.get("initial_split")
    if not isinstance(reward_split, list) or len(reward_split) != 4:
        raise SystemExit(
            f"{label} rewards initial_split must be a 4-item numeric list in {bundle_path}"
        )
    amounts = [genesis_amount(value, f"{label} reward split") for value in reward_split]
    if any(item < 0 for item in amounts):
        raise SystemExit(
            f"{label} rewards initial_split must contain only non-negative values in {bundle_path}"
        )
    if sum(amounts) != 1:
        raise SystemExit(
            f"{label} rewards initial_split must sum to 1 in {bundle_path}"
        )


def _is_positive_ratio(numerator: object, denominator: object) -> bool:
    return (
        type(numerator) is int
        and type(denominator) is int
        and 0 < numerator <= denominator
    )


def _validate_governance_thresholds(label: str, governance_args: dict, bundle_path: Path) -> None:
    thresholds = {}
    for level in ("approval", "emergency"):
        ratio = [governance_args[f"{level}_threshold_{part}"] for part in ("numerator", "denominator")]
        if not _is_positive_ratio(*ratio):
            raise SystemExit(
                f"{label} governance {level} threshold must be a valid positive ratio in {bundle_path}"
            )
        thresholds[level] = Fraction(*ratio)
    # An approved change can rewrite any state, so it needs as many votes as a block.
    if thresholds["approval"] <= Fraction(2, 3):
        raise SystemExit(f"{label} governance approval threshold must be more than two thirds in {bundle_path}")
    if thresholds["emergency"] < thresholds["approval"]:
        raise SystemExit(
            f"{label} governance emergency threshold must not be below the approval threshold in {bundle_path}"
        )


def validate_governance_config(
    *,
    label: str,
    contracts: list[dict],
    bundle_path: Path,
) -> dict:
    governance_contract = find_contract(
        contracts, "governance", bundle_path=bundle_path
    )
    governance_args = governance_contract.get("constructor_args")
    if not isinstance(governance_args, dict):
        raise SystemExit(
            f"{label} must pin governance constructor_args in {bundle_path}"
        )
    missing_governance_keys = [
        key
        for key in REQUIRED_GOVERNANCE_CONSTRUCTOR_ARGS
        if key not in governance_args
    ]
    if missing_governance_keys:
        raise SystemExit(
            f"{label} governance constructor_args must pin the full surface in "
            f"{bundle_path}; missing {missing_governance_keys}"
        )
    if governance_args["membership_contract_name"] != "validators":
        raise SystemExit(
            f"{label} governance membership_contract_name must be validators in {bundle_path}"
        )
    _validate_governance_thresholds(label, governance_args, bundle_path)
    for key in (
        "proposal_expiry_days",
        "min_patch_delay_blocks",
        "emergency_patch_delay_blocks",
        *UPGRADE_LEAD_TIME_KEYS,
    ):
        value = governance_args[key]
        if not _is_positive_integer(value):
            raise SystemExit(
                f"{label} governance {key} must be a positive integer in {bundle_path}"
            )
    return governance_args


def bundle_execution_schedule(payload: dict, *, bundle_path: Path) -> dict:
    """The genesis schedule timing a bundle's genesis is built with."""
    timing = payload.get("execution_schedule")
    if (
        not isinstance(timing, dict)
        or tuple(timing) != EXECUTION_SCHEDULE_TIMING_KEYS
        or not all(_is_positive_integer(value) for value in timing.values())
        or timing["cancel_cutoff_blocks"] >= timing["min_lead_blocks"]
    ):
        raise SystemExit(
            "contract bundle must pin execution_schedule as positive integer "
            "min_lead_blocks and cancel_cutoff_blocks, the cutoff below the lead, "
            f"in {bundle_path}"
        )
    return timing


def validate_upgrade_lead_times(
    contracts: list[dict], timing: dict, *, bundle_path: Path
) -> None:
    governance = find_contract(contracts, "governance", bundle_path=bundle_path)
    args = governance.get("constructor_args") or {}
    for key in UPGRADE_LEAD_TIME_KEYS:
        if not _is_positive_integer(args.get(key)):
            raise SystemExit(f"governance must pin a positive {key} in {bundle_path}")
    normal, emergency, floor = (args[key] for key in UPGRADE_LEAD_TIME_KEYS)
    if floor != timing["min_lead_blocks"]:
        raise SystemExit(
            "governance upgrade_lead_floor_blocks must equal the genesis "
            f"min_lead_blocks in {bundle_path}"
        )
    if not floor <= emergency <= normal:
        raise SystemExit(
            "governance upgrade lead times must not decrease from the floor to the "
            f"emergency and normal delays in {bundle_path}"
        )


def validate_currency_allocations(
    contracts: list[dict], *, bundle_name: str, bundle_path: Path
) -> None:
    currency = find_contract(contracts, "currency", bundle_path=bundle_path)
    args = currency.get("constructor_args")
    if not isinstance(args, dict) or set(args) != {"initial_balances"}:
        raise SystemExit(f"currency constructor requires only initial_balances in {bundle_path}")
    balances = args["initial_balances"]
    if not isinstance(balances, dict) or not balances:
        raise SystemExit(f"currency initial_balances must be non-empty in {bundle_path}")

    if bundle_name == "mainnet":
        if "local_founder_account" in currency:
            raise SystemExit(f"mainnet currency cannot redirect a local founder in {bundle_path}")
        if balances != load_mainnet_allocations():
            raise SystemExit(
                "mainnet currency initial_balances must match "
                f"contracts/mainnet_allocations.json in {bundle_path}"
            )
        return

    _validate_founder(currency, balances, bundle_path)


def _validate_founder(currency: dict, balances: dict, bundle_path: Path) -> None:
    founder = currency.get("local_founder_account")
    if (
        not isinstance(founder, str)
        or not re.fullmatch("[0-9a-f]{64}", founder)
        or founder not in balances
    ):
        raise SystemExit(f"currency requires a local_founder_account allocation in {bundle_path}")


def validate_validator_coordinator(contracts: list[dict], *, bundle_path: Path) -> None:
    names = [contract.get("name") for contract in contracts]
    if (
        names.count("validator_penalties") != 1
        or "validators" not in names
        or names.index("validator_penalties") > names.index("validators")
    ):
        raise SystemExit(
            "validator penalty coordinator must appear exactly once before "
            f"validators in {bundle_path}"
        )


def _validate_foundation(contracts: list[dict], *, bundle_path: Path) -> None:
    dao, owned = (
        find_contract(contracts, name, bundle_path=bundle_path)["constructor_args"]
        for name in (FOUNDATION, "foundation")
    )
    if owned["vk"] != FOUNDATION:
        raise SystemExit(f"mainnet foundation must belong to {FOUNDATION} in {bundle_path}")
    seats = dao["seats"]
    if len(seats) != FOUNDATION_MEMBERS or any(
        not ACCOUNT_KEY.fullmatch(member) or type(votes) is not int or votes != 1
        for member, votes in seats.items()
    ):
        raise SystemExit(
            f"{FOUNDATION} needs {FOUNDATION_MEMBERS} members with one vote each in {bundle_path}"
        )
    if json.dumps(dao["settings"], sort_keys=True) != json.dumps(FOUNDATION_RULES, sort_keys=True):
        raise SystemExit(f"{FOUNDATION} must have the rules {FOUNDATION_RULES} in {bundle_path}")


def validate_launch_shares(contracts: list[dict], *, bundle_path: Path) -> None:
    """Who starts with XIAN of the treasury: the foundation and the first validators."""
    _validate_foundation(contracts, bundle_path=bundle_path)
    roster = find_contract(contracts, "validators", bundle_path=bundle_path)["constructor_args"]
    bonuses = roster.get("genesis_bonuses") or {}
    if len(bonuses) > MAX_BONUSES or any(
        type(bonus) is not int or bonus != BONUS for bonus in bonuses.values()
    ):
        raise SystemExit(
            f"mainnet gives at most {MAX_BONUSES} validators a bonus of exactly "
            f"{BONUS} in {bundle_path}"
        )
    balances = load_mainnet_allocations()
    if Fraction(balances.get(FOUNDATION, 0)) != FOUNDATION_BALANCE:
        raise SystemExit(f"{FOUNDATION} must start with {FOUNDATION_BALANCE} XIAN")


def validate_product_contracts() -> None:
    """Every bundle deploys the pinned product contracts, from their pinned source."""
    contracts_dir = REPO_ROOT / "contracts"
    pins = json.loads((contracts_dir / "product_contracts.json").read_text(encoding="utf-8"))
    for pin in pins:
        source_path = contracts_dir / f"{pin['name']}.s.py"
        if hashlib.sha256(source_path.read_bytes()).hexdigest() != pin["sha256"]:
            raise SystemExit(
                f"{source_path.name} differs from its pin in product_contracts.json; "
                "run sync-product-contracts.py"
            )
    if (contracts_dir / FOUNDATION_SOURCE).read_text(encoding="utf-8") != foundation_source(
        contracts_dir
    ):
        raise SystemExit(
            f"{FOUNDATION_SOURCE} differs from what the DAO factory deploys; "
            "run sync-product-contracts.py"
        )
    for bundle_name in ACTIVE_BUNDLE_NAMES:
        bundle_path = contracts_dir / f"contracts_{bundle_name}.json"
        contracts = json.loads(bundle_path.read_text(encoding="utf-8"))["contracts"]
        for pin in pins:
            find_contract(contracts, pin["name"], bundle_path=bundle_path)


def _read_bundle(bundle_path: Path, registry: Path) -> dict:
    payload = read_unique_json(bundle_path)
    contracts = payload.get("contracts")
    if not isinstance(contracts, list) or not contracts:
        raise SystemExit(f"contract bundle has no contracts array: {bundle_path}")
    if registry.exists() and not same_json(read_unique_json(registry), payload.get("account_registry")):
        raise SystemExit(f"account_registry in {bundle_path} must match {registry.name}")
    return payload


def _validator_constructor(contracts: list[dict], bundle_path: Path) -> dict:
    validators_contract = find_contract(contracts, "validators", bundle_path=bundle_path)
    constructor_args = validators_contract.get("constructor_args")
    if not isinstance(constructor_args, dict):
        raise SystemExit(
            f"validators constructor_args must be an object in {bundle_path}"
        )

    missing_keys = [
        key
        for key in REQUIRED_VALIDATORS_CONSTRUCTOR_ARGS
        if key not in constructor_args
    ]
    if missing_keys:
        raise SystemExit(
            "validators constructor_args must pin the full validator "
            f"policy surface in {bundle_path}; missing {missing_keys}"
        )

    genesis_nodes = constructor_args["genesis_nodes"]
    if not isinstance(genesis_nodes, list) or not genesis_nodes:
        raise SystemExit(
            f"validators genesis_nodes must be a non-empty list in {bundle_path}"
        )

    registration_fee = constructor_args["genesis_registration_fee"]
    if genesis_amount(registration_fee, "genesis_registration_fee") <= 0:
        raise SystemExit(
            f"validators genesis_registration_fee must be positive in {bundle_path}"
        )
    return constructor_args


def validate_contract_bundles() -> None:
    contracts_dir = REPO_ROOT / "contracts"
    with read_launch_files(contracts_dir):
        CUTOVER.verify(contracts_dir, files=GENESIS_INPUTS)
        _validate_contract_bundles(contracts_dir)


def _validate_contract_bundles(contracts_dir: Path) -> None:
    bundle_paths = sorted(contracts_dir.glob("contracts_*.json"))
    expected_names = {f"contracts_{name}.json" for name in ACTIVE_BUNDLE_NAMES}
    actual_names = {path.name for path in bundle_paths}
    if actual_names != expected_names:
        raise SystemExit(
            "active contract bundles must match genesis bundle set exactly; "
            f"expected {sorted(expected_names)}, found {sorted(actual_names)}"
        )

    for bundle_name in ACTIVE_BUNDLE_NAMES:
        bundle_path = contracts_dir / f"contracts_{bundle_name}.json"
        registry = contracts_dir / f"{bundle_name}_account_registry.json"
        payload = _read_bundle(bundle_path, registry)
        contracts = payload["contracts"]
        validate_validator_coordinator(contracts, bundle_path=bundle_path)
        validate_upgrade_lead_times(
            contracts,
            bundle_execution_schedule(payload, bundle_path=bundle_path),
            bundle_path=bundle_path,
        )
        validate_currency_allocations(contracts, bundle_name=bundle_name, bundle_path=bundle_path)
        constructor_args = _validator_constructor(contracts, bundle_path)

        validate_rewards_config(
            label=f"canonical {bundle_name}",
            contracts=contracts,
            bundle_path=bundle_path,
        )

        if bundle_name == "mainnet":
            validate_launch_shares(contracts, bundle_path=bundle_path)
            validate_explicit_genesis_key_maps(
                label="canonical mainnet",
                constructor_args=constructor_args,
                genesis_nodes=constructor_args["genesis_nodes"],
                bundle_path=bundle_path,
            )
            validate_governance_config(
                label="canonical mainnet",
                contracts=contracts,
                bundle_path=bundle_path,
            )
            expected_validator_policy = {
                **MAINNET_ROSTER_POLICY,
                "selection_mode": "manual",
                "rebalance_interval": 720,
                "activation_delay_epochs": 1,
                "unbonding_period_days": 14,
                "max_commission_bps": 2000,
                "max_active_set_churn": 1,
                "min_bond_margin_bps": 500,
                "manual_override_enabled": True,
                "slash_destination": "dao",
                "duplicate_vote_slash_bps": 500,
                "duplicate_vote_jail": True,
                "max_new_power_bps": 2000,
                "downtime_jail_blocks": 500,
                "downtime_slash_bps": 0,
                "downtime_unjail_cooldown_hours": 24,
            }
            for key, expected_value in expected_validator_policy.items():
                value = constructor_args.get(key)
                if type(value) is not type(expected_value) or value != expected_value:
                    raise SystemExit(
                        f"canonical mainnet validators {key} must be "
                        f"{expected_value!r} in {bundle_path}"
                    )

        print(f"validated {bundle_path.relative_to(REPO_ROOT)}")


def validate_pinned_fee_policy(manifest_path: Path, manifest: dict) -> None:
    """Hard chi caps are a network decision: the manifest pins them canonically."""
    pinned = json.loads(manifest_path.read_text()).get("fee_policy")
    if pinned is None or pinned != manifest["fee_policy"]:
        raise SystemExit(
            "canonical network manifests must pin the canonical fee_policy "
            f"(tx_fee_mode, max_tx_chi, max_block_chi) in {manifest_path}"
        )


def validate_execution_schedule(manifest_path: Path, manifest: dict) -> None:
    """A manifest declares its genesis schedule timing and its replay floor."""
    if "replay_floor" not in json.loads(manifest_path.read_text()):
        raise SystemExit(
            "canonical network manifests must declare replay_floor (null until a "
            f"certified snapshot exists) in {manifest_path}"
        )
    bundle = manifest["genesis"]["bundle"]
    bundle_path = REPO_ROOT / "contracts" / f"contracts_{bundle}.json"
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    if manifest["execution_schedule"] != bundle_execution_schedule(
        payload, bundle_path=bundle_path
    ):
        raise SystemExit(
            "network manifest execution_schedule must match the genesis schedule "
            f"timing of the {bundle} bundle in {manifest_path}"
        )


def validate_rendered_execution_schedule(
    manifest_path: Path, manifest: dict, genesis: dict
) -> None:
    schedule = _genesis_state(genesis).get(EXECUTION_POLICY_KEY) or {}
    rendered = {key: schedule.get(key) for key in EXECUTION_SCHEDULE_TIMING_KEYS}
    if rendered != manifest["execution_schedule"]:
        raise SystemExit(
            "network manifest execution_schedule must match the genesis schedule "
            f"{rendered} in {manifest_path}"
        )


def _genesis_state(genesis: dict) -> dict:
    return {entry["key"]: entry["value"] for entry in genesis["abci_genesis"]["genesis"]}


def validate_named_holders(genesis: dict) -> None:
    state = _genesis_state(genesis)
    for key, balance in state.items():
        if not key.startswith("currency.balances:") or not balance:
            continue
        holder = key.removeprefix("currency.balances:")
        if not ACCOUNT_KEY.fullmatch(holder) and not state.get(f"{holder}.__xian_ir_v1__"):
            raise SystemExit(f"final mainnet funds undeployed contract {holder!r}")


def _validate_genesis_stake(state: dict, members: list[str]) -> None:
    # Fresh genesis only seeds self stake. No delegated positions are migrated.
    bonds = {}
    for key, value in state.items():
        if key.startswith("validators.self_bond:"):
            bonds[key.removeprefix("validators.self_bond:")] = genesis_amount(value, key)
        if key.startswith("validators.total_delegated:") and genesis_amount(value, key):
            raise SystemExit("final mainnet cannot seed delegated stake")
    if bonds.keys() != set(members):
        raise SystemExit("final mainnet self bonds must match the validator roster")
    for floor in ("min_self_bond", "min_total_bond"):
        if min(bonds.values()) < MAINNET_ROSTER_POLICY[floor]:
            raise SystemExit(f"final mainnet validator below {floor}")
    escrow = genesis_amount(state.get("currency.balances:validators"), "validator escrow")
    if sum(bonds.values()) != escrow:
        raise SystemExit("final mainnet validator escrow must equal the sum of self bonds")


def _validate_listed_accounts(state: dict, transition_chi: int) -> None:
    """A listed address only gets keys by paying for them itself."""
    for key in state:
        if not key.startswith(LEGACY_PREFIX):
            continue
        address = key.removeprefix(LEGACY_PREFIX)
        balance = genesis_amount(state.get(f"currency.balances:{address}", 0), address)
        if balance * state["chi_cost.S:value"] < transition_chi:
            raise SystemExit(f"final mainnet lists {address}, but {address} cannot pay its upgrade")


def _validate_genesis_roster(state: dict) -> None:
    # The genesis builder already reconciles consensus keys and powers against
    # the application roster. Check that the rendered roster honors launch policy.
    for name, expected in MAINNET_ROSTER_POLICY.items():
        if state.get(f"validators.config:{name}") != expected:
            raise SystemExit(f"final mainnet validator policy mismatch for {name}")
    members = state.get("validators.active_validators")
    max_validators = MAINNET_ROSTER_POLICY["max_validators"]
    if not isinstance(members, list) or not 1 <= len(members) <= max_validators:
        raise SystemExit("final mainnet validator roster is empty or exceeds max_validators")
    if len(set(members)) != len(members):
        raise SystemExit("final mainnet validator roster contains duplicates")
    for member in members:
        if state.get(f"validators.powers:{member}") != MAINNET_EQUAL_POWER:
            raise SystemExit(f"final mainnet validator {member} has incorrect voting power")
    _validate_genesis_stake(state, members)


def _validate_people(state: dict) -> None:
    """Every operator and member is a real person with a public key record."""
    members = [
        key.removeprefix(FOUNDATION_SEAT_PREFIX)
        for key in state
        if key.startswith(FOUNDATION_SEAT_PREFIX)
    ]
    for member in members:
        if not state.get(f"{RECORD_PREFIX}{member}"):
            raise SystemExit(f"final mainnet foundation member {member} lacks a custody record")
    roster = state["validators.active_validators"]
    rewarded = [state.get(f"validators.reward_keys:{validator}") for validator in roster]
    managers = [state.get(role) for role in GENESIS_ROLES]
    if placeholders := MAINNET_PLACEHOLDERS.intersection(
        [*members, *roster, *rewarded, *managers]
    ):
        raise SystemExit(f"final mainnet still names placeholders: {sorted(placeholders)}")


def validate_final_mainnet_genesis(genesis: dict) -> None:
    validate_named_holders(genesis)
    policy = validate_account_genesis(genesis["abci_genesis"])
    if policy is None or policy.version != 2:
        raise SystemExit("final mainnet requires strict account policy v2 at genesis")
    state = _genesis_state(genesis)
    _validate_genesis_roster(state)
    _validate_listed_accounts(state, policy.transition_chi)
    for role in GENESIS_ROLES:
        holder = state.get(role)
        if holder is not None and not (
            state.get(f"{RECORD_PREFIX}{holder}") or state.get(f"{holder}.__xian_ir_v1__")
        ):
            raise SystemExit(f"final mainnet {role} lacks a custody record or deployed code")
    _validate_people(state)


def validate_rendered_allocations(genesis: dict) -> None:
    expected = {
        holder: Fraction(amount)
        for holder, amount in load_mainnet_allocations().items()
    }
    state = _genesis_state(genesis)
    prefix = "currency.balances:"
    balances = {
        key.removeprefix(prefix): genesis_amount(value, key)
        for key, value in state.items()
        if key.startswith(prefix)
    }
    if balances != expected:
        raise SystemExit("rendered XIAN balances differ from mainnet_allocations.json")
    supply = genesis_amount(state.get("currency.metadata:total_supply"), "XIAN supply")
    if supply != sum(expected.values()):
        raise SystemExit("rendered XIAN supply differs from mainnet_allocations.json")


def validate_pinned_genesis(manifest_path: Path, manifest: dict) -> None:
    """Reconcile mainnet even in rehearsal and check any pinned genesis digest."""
    pinned = manifest["genesis_sha256"]
    genesis = manifest["genesis"]
    mainnet = genesis.get("bundle") == "mainnet"
    if pinned is None and not mainnet:
        return
    if genesis["kind"] != "bundle":
        raise SystemExit(
            f"canonical manifests pin genesis_sha256 only for bundle genesis in {manifest_path}"
        )
    rendered = build_bundle_network_genesis(
        chain_id=manifest["chain_id"],
        network=genesis["bundle"],
        contracts_dir=REPO_ROOT / "contracts",
        genesis_time=genesis["genesis_time"],
        runtime_features=manifest["runtime_features"],
        fee_policy=manifest["fee_policy"],
    )
    validate_rendered_execution_schedule(manifest_path, manifest, rendered)
    if pinned is not None:
        built = genesis_sha256(rendered)
        if built != pinned:
            raise SystemExit(
                f"genesis_sha256 mismatch in {manifest_path}: pinned {pinned}, the "
                f"{genesis['bundle']} bundle builds {built}"
            )
    if mainnet:
        validate_rendered_allocations(rendered)
        build = manifest.get("genesis_build") or {}
        if build.get("status") != "draft-rehearsal":
            validate_final_mainnet_genesis(rendered)


def validate_mainnet_genesis_pin(manifest_path: Path, manifest: dict) -> None:
    """A draft mainnet must list the pin as a finalization item; a final one must pin it."""
    genesis_build = manifest["genesis_build"] or {}
    if genesis_build.get("status") == "draft-rehearsal":
        if not any(
            "genesis_sha256" in item for item in genesis_build["finalization_required"]
        ):
            raise SystemExit(
                "draft mainnet must list pinning genesis_sha256 as a finalization item "
                f"in {manifest_path}"
            )
        return
    if manifest["genesis_sha256"] is None:
        raise SystemExit(
            f"canonical mainnet must pin genesis_sha256 in {manifest_path}"
        )


def _validate_bundle_genesis(
    manifest_path: Path, manifest: dict, *, network: str
) -> None:
    genesis = manifest["genesis"]
    if genesis["kind"] != "bundle" or genesis["bundle"] != network:
        raise SystemExit(
            f"canonical {network} must derive genesis from the {network} bundle "
            f"in {manifest_path}"
        )
    if genesis["genesis_time"] is None:
        raise SystemExit(
            f"canonical {network} must pin genesis_time in {manifest_path}"
        )


def _validate_registry_release(
    manifest_path: Path, manifest: dict, *, network: str
) -> None:
    if manifest["node_image_mode"] != "registry":
        raise SystemExit(
            f"canonical {network} must pin published registry images in {manifest_path}"
        )
    image = manifest["node_integrated_image"]
    if image is None:
        raise SystemExit(
            f"canonical {network} registry image mode requires "
            f"node_integrated_image in {manifest_path}"
        )
    if re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", image) is None:
        raise SystemExit(
            f"canonical {network} must pin an immutable image digest for "
            f"node_integrated_image in {manifest_path}"
        )


def _validate_malachite_release(
    manifest_path: Path, manifest: dict, *, network: str
) -> None:
    release = manifest["node_release_manifest"]
    if not isinstance(release, dict):
        raise SystemExit(
            f"canonical {network} must embed node release provenance in {manifest_path}"
        )
    if release.get("schema_version") != 2 or release.get("consensus") != {"engine": "malachite"}:
        raise SystemExit(
            f"canonical {network} must pin a schema 2 Malachite release recipe "
            f"in {manifest_path}"
        )
    # Operator bundles go through the CLI manifest reader. Verify all pins survive it.
    raw_release = json.loads(manifest_path.read_text())["node_release_manifest"]
    if raw_release != release:
        raise SystemExit(
            f"network manifest reader did not preserve the release recipe in {manifest_path}"
        )


def _validate_draft_release(
    manifest_path: Path, manifest: dict, *, network: str
) -> None:
    if manifest["node_image_mode"] != "local_build":
        raise SystemExit(
            f"draft {network} must use local_build until release images are accepted "
            f"in {manifest_path}"
        )
    items = manifest["genesis_build"].get("finalization_required")
    if not isinstance(items, list) or RELEASE_FINALIZATION_ITEM not in items:
        raise SystemExit(
            f"draft {network} must list release and image finalization in {manifest_path}"
        )


def _validate_draft_bundle() -> None:
    """The draft runs one known validator, so every vote needs its whole weight."""
    path = REPO_ROOT / "contracts" / "contracts_mainnet.json"
    contracts = json.loads(path.read_text(encoding="utf-8"))["contracts"]
    roster, governance = (
        find_contract(contracts, name, bundle_path=path)["constructor_args"]
        for name in ("validators", "governance")
    )
    if roster["genesis_nodes"] != [CANONICAL_MAINNET_BOOTSTRAP_VALIDATOR]:
        raise SystemExit(f"draft mainnet must start from the one accepted bootstrap validator in {path}")
    for level in ("approval", "emergency"):
        if any(governance[f"{level}_threshold_{part}"] != 1 for part in ("numerator", "denominator")):
            raise SystemExit(f"draft mainnet governance must start at 1/1 thresholds in {path}")


def _validate_runtime_release(
    manifest_path: Path, manifest: dict, *, network: str
) -> None:
    _validate_malachite_release(manifest_path, manifest, network=network)
    if (manifest.get("genesis_build") or {}).get("status") == "draft-rehearsal":
        _validate_draft_release(manifest_path, manifest, network=network)
        _validate_draft_bundle()
    else:
        _validate_registry_release(manifest_path, manifest, network=network)


def validate_canonical_mainnet(manifest_path: Path, manifest: dict) -> None:
    if manifest["chain_id"] != CANONICAL_MAINNET_CHAIN_ID:
        raise SystemExit(
            f"canonical mainnet chain_id must be {CANONICAL_MAINNET_CHAIN_ID} in {manifest_path}"
        )
    _validate_bundle_genesis(manifest_path, manifest, network="mainnet")
    validate_mainnet_genesis_pin(manifest_path, manifest)
    _validate_runtime_release(manifest_path, manifest, network="mainnet")


CANONICAL_NETWORK_RULES = {
    "mainnet": validate_canonical_mainnet,
}


def _read_network_manifest(path: Path) -> dict:
    try:
        from xian_cli.models import read_network_manifest
    except ModuleNotFoundError as exc:
        if exc.name not in {"xian_cli", "xian_cli.models"}:
            raise
        raise SystemExit(
            "xian-cli must be installed in the current environment; run this "
            "script via `uv run --project ../xian-cli python ./scripts/validate-manifests.py`"
        ) from exc
    return read_network_manifest(path)


def validate_network_manifests() -> None:
    manifest_paths = sorted((REPO_ROOT / "networks").glob("*/manifest.json"))
    if not manifest_paths:
        raise SystemExit("no canonical manifests found under networks/")

    for manifest_path in manifest_paths:
        manifest = _read_network_manifest(manifest_path)
        network = manifest_path.parent.name
        if manifest["name"] != network:
            raise SystemExit(f"manifest name must match its network directory in {manifest_path}")
        validate_pinned_fee_policy(manifest_path, manifest)
        validate_execution_schedule(manifest_path, manifest)
        validate_pinned_genesis(manifest_path, manifest)
        if manifest.get("runtime_features") != {"zk": False}:
            raise SystemExit(f"default network must disable private pools in {manifest_path}")
        if manifest.get("privacy_artifact_catalog") or manifest.get("shielded_relayers"):
            raise SystemExit(f"default network must omit legacy privacy catalogs and relayers in {manifest_path}")
        network_rules = CANONICAL_NETWORK_RULES.get(network)
        if network_rules is not None:
            network_rules(manifest_path, manifest)
        print(f"validated {manifest_path.relative_to(REPO_ROOT)}")


def main() -> int:
    with read_launch_files(REPO_ROOT / "contracts"):
        validate_contract_bundles()
        verify_token_factory_artifacts()
        validate_product_contracts()
        validate_network_manifests()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
