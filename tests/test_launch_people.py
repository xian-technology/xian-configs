"""The names of the launch go from one file into the draft."""

import copy
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import launch_people  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "validate_manifests", ROOT / "scripts" / "validate-manifests.py"
)
validate_manifests = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate_manifests)

OPERATORS = [f"{n}{n}" * 32 for n in range(1, 6)]
MEMBERS = [letter * 64 for letter in "abc"]


@pytest.fixture(scope="module")
def people():
    from xian_accounts import hybrid

    return {
        "operators": [
            {
                "account": name,
                "consensus_key": hybrid.backend().generate_keypair()[0].hex(),
            }
            for name in OPERATORS
        ],
        "foundation_members": MEMBERS,
        "nameservice_manager": "con_foundation",
        "dex_owner": "con_foundation",
    }


@pytest.fixture(scope="module")
def records():
    from xian_py.account_master import MasterAccountTransitionDraft

    return {
        name: MasterAccountTransitionDraft("xian-mainnet-1", name, 0).active["record"]
        for name in [*OPERATORS, *MEMBERS]
    }


@pytest.fixture
def contracts(tmp_path):
    return shutil.copytree(ROOT / "contracts", tmp_path / "contracts")


def _arguments(contracts):
    bundle = json.loads((contracts / "contracts_mainnet.json").read_text())
    return {row["name"]: row["constructor_args"] for row in bundle["contracts"]}, bundle


def test_the_filled_draft_passes_the_final_checks(contracts, people, records, monkeypatch):
    from xian.genesis_builder import build_bundle_network_genesis

    launch_people.fill(contracts, people, records)
    monkeypatch.setattr(validate_manifests, "REPO_ROOT", contracts.parent)
    validate_manifests.validate_contract_bundles()
    manifest = json.loads((ROOT / "networks" / "mainnet" / "manifest.json").read_text())
    genesis = build_bundle_network_genesis(
        chain_id=manifest["chain_id"],
        network="mainnet",
        genesis_time=manifest["genesis"]["genesis_time"],
        runtime_features=manifest["runtime_features"],
        fee_policy=manifest["fee_policy"],
        contracts_dir=contracts,
    )
    validate_manifests.validate_rendered_allocations(genesis)
    validate_manifests.validate_final_mainnet_genesis(genesis)

    state = validate_manifests._genesis_state(genesis)
    assert state["validators.active_validators"] == OPERATORS
    assert {state[f"validators.bonus_stake:{name}"] for name in OPERATORS} == {500000}
    assert state["currency.balances:validators"] == 2500000
    assert state["currency.balances:dao"] == 107611111
    assert {state[f"con_dao_power.units:seat-con_foundation:{name}"] for name in MEMBERS} == {1}


def test_one_operator_can_rehearse_the_launch(contracts, people, records):
    launch_people.fill(contracts, people | {"operators": people["operators"][:1]}, records)
    arguments, _ = _arguments(contracts)
    assert arguments["validators"]["genesis_nodes"] == OPERATORS[:1]
    assert arguments["currency"]["initial_balances"]["validators"] == "500000"


def test_a_reward_account_can_differ_from_the_operator(contracts, people, records):
    [first, *others] = people["operators"]
    changed = people | {"operators": [first | {"reward_account": MEMBERS[0]}, *others]}
    launch_people.fill(contracts, changed, records)
    arguments, _ = _arguments(contracts)
    keys = arguments["validators"]["genesis_reward_keys"]
    assert keys == {name: name for name in OPERATORS} | {OPERATORS[0]: MEMBERS[0]}


def test_votes_of_governance_need_four_of_five(contracts, people, records):
    launch_people.fill(contracts, people, records)
    arguments, _ = _arguments(contracts)
    governance = arguments["governance"]
    for level in ("approval", "emergency"):
        assert governance[f"{level}_threshold_numerator"] == 4
        assert governance[f"{level}_threshold_denominator"] == 5


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda p: p.update(operators=[]), "1 to 5 operators"),
        (
            lambda p: p.update(operators=[*p["operators"], p["operators"][0]]),
            "1 to 5 operators",
        ),
        (
            lambda p: p.update(operators=p["operators"][:2] + p["operators"][:1]),
            "twice",
        ),
        (
            lambda p: p.update(foundation_members=MEMBERS[:2]),
            "three foundation members",
        ),
        (
            lambda p: p.update(foundation_members=[*MEMBERS[:2], MEMBERS[0]]),
            "three foundation members",
        ),
        (lambda p: p.update(foundation_members=dict.fromkeys(MEMBERS)), "three foundation members"),
        (lambda p: p.update(foundation_members=[*MEMBERS[:2], []]), "three foundation members"),
        (lambda p: p["foundation_members"].__setitem__(2, "ee" * 32), "no key record"),
        (lambda p: p["foundation_members"].__setitem__(2, "con_foundation"), "no key record"),
        (lambda p: p["operators"][4].update(account="ee" * 32), "no key record"),
        (lambda p: p["operators"][4].update(account="con_foundation"), "no key record"),
        (lambda p: p["operators"][2].update(account=[]), "operator 3 .*account"),
        (lambda p: p["operators"][2].update(reward_account={}), "no key record"),
        (lambda p: p["operators"][4].update(reward_account="ee" * 32), "no key record"),
        (lambda p: p.update(dex_owner="ee" * 32), "no key record"),
        (lambda p: p.pop("dex_owner"), "fields"),
        (lambda p: p.update(extra=1), "fields"),
        # A typo in the optional field would send the rewards to the operator.
        (lambda p: p["operators"][4].update(reward_acount=MEMBERS[0]), "operator 5 .*fields"),
        (lambda p: p["operators"][4].pop("consensus_key"), "operator 5 .*fields"),
        (lambda p: p["operators"][0].update(consensus_key="ab" * 32), "operator 1 .*ML-DSA-65"),
        (lambda p: p["operators"][0].update(consensus_key="AB" * 1952), "operator 1 .*ML-DSA-65"),
        (lambda p: p["operators"][0].update(consensus_key="zz" * 1952), "operator 1 .*ML-DSA-65"),
        (lambda p: p["operators"][0].update(consensus_key=None), "operator 1 .*ML-DSA-65"),
        (
            lambda p: p["operators"][2].update(consensus_key=p["operators"][0]["consensus_key"]),
            "consensus key.*twice",
        ),
        (lambda p: p["operators"].__setitem__(0, None), "operator 1 .*fields"),
        (lambda p: p.update(operators=None), "1 to 5 operators"),
        (lambda p: p.update(operators=OPERATORS), "operator 1 .*fields"),
    ],
)
def test_incomplete_people_are_refused_before_anything_is_written(
    contracts, people, records, change, message
):
    before = {path.name: path.read_bytes() for path in contracts.glob("*.json")}
    changed = copy.deepcopy(people)
    change(changed)
    with pytest.raises(ValueError, match=message):
        launch_people.fill(contracts, changed, records)
    assert before == {path.name: path.read_bytes() for path in contracts.glob("*.json")}


def test_record_input_is_an_account_mapping(contracts, people, records):
    with pytest.raises(ValueError, match="records"):
        launch_people.fill(contracts, people, list(records))


def test_only_public_records_reach_the_draft(contracts, people, records):
    before = {path.name: path.read_bytes() for path in contracts.glob("*.json")}
    member = MEMBERS[0]
    backup = records[member] | {"private_key": "fixture-only"}
    with pytest.raises(ValueError, match="public record") as error:
        launch_people.fill(contracts, people, records | {member: backup})
    assert "fixture-only" not in str(error.value)
    assert before == {path.name: path.read_bytes() for path in contracts.glob("*.json")}


def test_extra_records_still_need_canonical_handles(contracts, people, records):
    with pytest.raises(ValueError, match="account"):
        launch_people.fill(contracts, people, records | {"A" * 64: records[MEMBERS[0]]})


@pytest.mark.parametrize("count", [0, 2])
def test_draft_needs_exactly_one_target_for_each_launch_role(
    contracts, people, records, count
):
    path = contracts / "contracts_mainnet.json"
    bundle = json.loads(path.read_text())
    target = next(row for row in bundle["contracts"] if row["name"] == "con_pairs")
    bundle["contracts"].remove(target)
    bundle["contracts"].extend([target] * count)
    path.write_text(json.dumps(bundle))
    before = {path.name: path.read_bytes() for path in contracts.glob("*.json")}
    with pytest.raises(ValueError, match="con_pairs"):
        launch_people.fill(contracts, people, records)
    assert before == {path.name: path.read_bytes() for path in contracts.glob("*.json")}


def test_the_command_writes_the_two_files(contracts, people, records, tmp_path, capsys):
    arguments = ["--contracts-dir", str(contracts)]
    for name, document in (("people", people), ("records", records)):
        (tmp_path / name).write_text(json.dumps(document))
        arguments += [f"--{name}", str(tmp_path / name)]
    launch_people.main(arguments)
    _, bundle = _arguments(contracts)
    assert set(bundle["account_registry"]["records"]) == {*OPERATORS, *MEMBERS}
    assert "5 operators" in capsys.readouterr().out


def test_refilling_the_draft_cannot_erase_cutover_balances(contracts, people, records, tmp_path):
    import cutover_allocations
    from nacl.signing import SigningKey

    launch_people.fill(contracts, people, records)
    holder = bytes(SigningKey(bytes(32)).verify_key).hex()
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(
        json.dumps(
            {
                "schema": "xian.balance_snapshot.v1",
                "source": {"chain_id": "old", "height": 1, "block_hash": "ab" * 32},
                "totals": {"XIAN": "50", "USDC": "0"},
                "balances": [{"address": holder, "XIAN": "50", "USDC": "0"}],
            }
        )
    )
    allocation = contracts / "mainnet_allocations.json"
    out = tmp_path / "cutover"
    cutover_allocations.main(
        ["--snapshot", str(snapshot), "--base", str(allocation), "--output-dir", str(out)]
    )
    shutil.copyfile(out / allocation.name, allocation)
    assert json.loads(allocation.read_text())["currency"]["balances"][holder] == "50"
    before = {path.name: path.read_bytes() for path in contracts.glob("*.json")}
    with pytest.raises(ValueError, match="cutover"):
        launch_people.fill(contracts, people, records)
    assert before == {path.name: path.read_bytes() for path in contracts.glob("*.json")}


def test_storage_failure_leaves_both_launch_files_intact(contracts, people, records, file_limit):
    paths = [contracts / name for name in ("mainnet_allocations.json", "contracts_mainnet.json")]
    before = [path.read_bytes() for path in paths]
    with file_limit(4096), pytest.raises(OSError):
        launch_people.fill(contracts, people, records)
    assert [path.read_bytes() for path in paths] == before
    launch_people.fill(contracts, people, records)
    assert _arguments(contracts)[0]["validators"]["genesis_nodes"] == OPERATORS


def test_the_command_names_a_file_that_is_not_json(contracts, records, tmp_path):
    (tmp_path / "people").write_text("{")
    (tmp_path / "records").write_text(json.dumps(records))
    arguments = ["--people", str(tmp_path / "people"), "--records", str(tmp_path / "records")]
    with pytest.raises(SystemExit, match="line 1"):
        launch_people.main([*arguments, "--contracts-dir", str(contracts)])
