"""Balances of the old network become the allocation and the upgrade list of the new one.

All addresses and amounts here are invented.
"""

import hashlib
import json
import os
import sys
from fractions import Fraction
from pathlib import Path

import pytest
from nacl.signing import SigningKey

ROOT = Path(
    os.environ.get("XIAN_CONFIGS_SOURCE_ROOT", Path(__file__).absolute().parents[1])
)
sys.path.insert(0, str(ROOT / "scripts"))
import cutover_allocations as cutover  # noqa: E402
from mainnet_allocations import load_allocation_balances  # noqa: E402

FOUNDATION = "con_foundation"
# The other shares: the foundation and the bonus stake of the draft's one validator.
SHARES = {FOUNDATION: "1000000", "validators": "500000"}
# The identity point: hex like a key, but nobody can sign for it.
NO_KEY = "01" + "00" * 31


def address(seed):
    return bytes(SigningKey(seed.to_bytes(32, "big")).verify_key).hex()


A, B, C, D = (address(seed) for seed in range(1, 5))


@pytest.fixture(scope="module")
def public_records():
    from xian_py.account_master import MasterAccountTransitionDraft

    return {
        account: MasterAccountTransitionDraft("xian-mainnet-1", account, 0).active["record"]
        for account in (A, B, C, D)
    }


def total(texts):
    value = sum(Fraction(text) for text in texts)
    return cutover.text(int(value * cutover.UNIT))


def snapshot(rows, **changes):
    balances = [{"address": a, "XIAN": xian, "USDC": usdc} for a, xian, usdc in rows]
    totals = {
        asset: total(row[asset] for row in balances if isinstance(row[asset], str))
        for asset in ("XIAN", "USDC")
    }
    return {
        "schema": "xian.balance_snapshot.v1",
        "source": {"chain_id": "xian-old-1", "height": 7, "block_hash": "ab" * 32},
        "totals": totals,
        "balances": balances,
    } | changes


@pytest.fixture
def run(tmp_path):
    base = tmp_path / "base.json"
    base.write_text((ROOT / "contracts" / "mainnet_allocations.json").read_text())

    def build(rows, *, records=None, name="out", raw=None, base_path=base, **options):
        source = tmp_path / "snapshot.json"
        source.write_text(raw or json.dumps(snapshot(rows)))
        arguments = ["--snapshot", source, "--base", base_path, "--output-dir", tmp_path / name]
        if records is not None:
            (tmp_path / "records.json").write_text(json.dumps(records))
            arguments += ["--records", tmp_path / "records.json"]
        for option, value in options.items():
            arguments += ["--" + option.replace("_", "-"), value]
        cutover.main([str(argument) for argument in arguments])
        return {path.stem: path for path in (tmp_path / name).iterdir()}

    return build


def read(path):
    return json.loads(path.read_text())


def test_holders_are_paid_out_of_the_share_of_the_dao(run):
    files = run([(A, "1000.5", "0"), (B, "9.999", "3"), (C, "0", "12.25"), (D, "10", "0")])
    balances = load_allocation_balances(files["mainnet_allocations"])
    assert balances == {
        **SHARES,
        "dao": "109610080.5",
        A: "1000.5",
        B: "10",
        C: "10",
        D: "10",
    }
    assert sum(map(Fraction, balances.values())) == 111_111_111
    registry = read(files["mainnet_account_registry"])
    assert registry == {
        "policy": {"version": 2, "transition_chi": 4096, "enrollment_open": True},
        "records": {},
        "legacy": sorted([A, B, C, D]),
    }
    usdc = read(files["usdc_balances"])
    assert usdc["balances"] == {B: "3", C: "12.25"}
    assert usdc["total"] == "15.25"
    report = read(files["report"])
    assert report["rule"] == {"minimum_xian": "10", "minimum_usdc": "1"}
    assert report["top_up"] == {"addresses": 2, "xian": "10.001"}
    assert report["ignored"] == {"addresses": 0, "xian": "0", "usdc": "0"}
    assert report["listed"] == {
        "addresses": 4,
        "xian": "1020.499",
        "usdc": "15.25",
        "usdc_only": 1,
    }
    assert report["supply"] == {
        "holders": "1030.5",
        "dao_before": "109611111",
        "dao_after": "109610080.5",
        "other_shares": SHARES,
        "total": "111111111",
    }
    assert report["upgrade"] == {"transition_chi": 4096, "chi_per_xian": 500, "xian": "8.192"}
    # The genesis input itself says what was added, for how many and how much.
    notes = " ".join(read(files["mainnet_allocations"])["notes"])
    assert "10 XIAN" in notes and "2 addresses" in notes and "10.001 XIAN" in notes


def test_small_balances_stay_out_unless_the_address_holds_usdc(run):
    rows = [
        (A, "9.999999999999999999999999999999", "0.999999"),  # just below both
        (B, "10", "0"),
        (C, "0.5", "1"),
        (D, "0", "0.25"),
        (address(5), "10", "0.75"),
        (address(6), "3", "0"),
    ]
    files = run(rows)
    balances = load_allocation_balances(files["mainnet_allocations"])
    kept = {B: "10", C: "10", address(5): "10"}
    assert balances == SHARES | {"dao": "109611081"} | kept
    assert read(files["mainnet_account_registry"])["legacy"] == sorted(kept)
    assert read(files["usdc_balances"])["balances"] == {C: "1", address(5): "0.75"}
    report = read(files["report"])
    assert report["ignored"] == {
        "addresses": 3,
        "xian": "12.999999999999999999999999999999",
        "usdc": "1.249999",
    }
    assert report["top_up"] == {"addresses": 1, "xian": "9.5"}
    for asset in ("xian", "usdc"):
        parts = ("listed", "with_record", "ignored", "not_carried")
        assert sum(Fraction(report[part][asset]) for part in parts) == Fraction(
            report["snapshot"][asset]
        )
    # The genesis input itself names both numbers and what stayed out.
    notes = " ".join(read(files["mainnet_allocations"])["notes"])
    for said in ("less than 10 XIAN and less than 1 USDC", "3 addresses", "1.249999 USDC"):
        assert said in notes


def test_both_minimums_are_inputs(run):
    rows = [(A, "11", "4"), (B, "11", "5"), (C, "12", "0")]
    files = run(rows, minimum_xian="12", minimum_usdc="5")
    balances = load_allocation_balances(files["mainnet_allocations"])
    assert A not in balances and balances[B] == balances[C] == "12"
    assert read(files["report"])["rule"] == {"minimum_xian": "12", "minimum_usdc": "5"}
    with pytest.raises(SystemExit, match="plain decimal"):
        run(rows, minimum_usdc="-1")


def test_the_bridge_must_cover_the_wrapped_supply(run):
    rows = [(A, "500", "0"), (B, "3", "0"), ("con_bridge", "900", "0")]
    files = run(rows, bridge_address=A, wrapped_supply="500")
    assert read(files["report"])["bridge"] == {"address": A, "xian": "500", "wrapped": "500"}
    assert read(run(rows)["report"])["bridge"] is None
    for bridge, wrapped, message in (
        (A, "500.000001", "holds 500 XIAN, less than the 500.000001 wrapped"),
        (C, "1", "not in the snapshot"),
        (B, "1", "gets no balance"),
        ("con_bridge", "1", "gets no balance"),
    ):
        with pytest.raises(SystemExit, match=message):
            run(rows, bridge_address=bridge, wrapped_supply=wrapped)
    for lone in ({"bridge_address": A}, {"wrapped_supply": "1"}):
        with pytest.raises(SystemExit, match="together"):
            run(rows, **lone)


def test_blank_bridge_address_stops_cutover_with_a_clear_error(run, tmp_path):
    with pytest.raises(SystemExit, match="bridge"):
        run([(A, "10", "0")], bridge_address="", wrapped_supply="1")
    assert not (tmp_path / "out").exists()


def test_what_nobody_can_upgrade_stays_with_the_dao_and_is_reported(run):
    rows = [
        (A, "50", "1"),
        (B.upper(), "5", "2"),
        (A.upper(), "1", "0"),
        (NO_KEY, "7", "0"),
        (C[:-1], "3", "0"),
        (" " + C, "2", "0"),
        ("con_pairs", "400", "900"),
        ("masternodes", "100", "0"),
        ("cafe", "0", "0.5"),
        (D, "0", "0"),
    ]
    files = run(rows)
    balances = load_allocation_balances(files["mainnet_allocations"])
    assert balances == SHARES | {"dao": "109611061", A: "50"}
    assert read(files["mainnet_account_registry"])["legacy"] == [A]
    assert read(files["usdc_balances"])["balances"] == {A: "1"}
    left = read(files["report"])["not_carried"]
    assert left["xian"] == "518" and left["usdc"] == "902.5"
    assert {kind: [e["address"] for e in left[kind]] for kind in cutover.LEFT} == {
        "uppercase": sorted([B.upper(), A.upper()]),
        "invalid_key": sorted([NO_KEY, C[:-1], " " + C]),
        "contract_name": ["cafe", "con_pairs", "masternodes"],
    }
    assert left["empty"] == 1
    same = {e["address"]: e["lowercase_also_present"] for e in left["uppercase"]}
    assert same == {A.upper(): True, B.upper(): False}


@pytest.mark.parametrize("records", [{A: {"private_key": "fixture-only"}}, {A: None}, []])
def test_invalid_records_cannot_exclude_a_holder_from_enrollment(run, tmp_path, records):
    with pytest.raises(SystemExit, match="record") as error:
        run([(A, "0", "2")], records=records)
    assert "fixture-only" not in str(error.value)
    if isinstance(records, dict):
        assert "public record 1" in str(error.value)
    assert not (tmp_path / "out").exists()


def test_an_address_with_a_record_gets_its_balance_but_no_listing_and_no_top_up(run, public_records):
    files = run(
        [(C, "14", "0"), (A, "1", "2"), (B, "9", "0")],
        records=public_records,
    )
    balances = load_allocation_balances(files["mainnet_allocations"])
    assert balances == SHARES | {"dao": "109611096", A: "1", C: "14"}
    registry = read(files["mainnet_account_registry"])
    assert registry["legacy"] == [] and set(registry["records"]) == {A, B, C, D}
    assert "enrollment_open" not in registry["policy"]
    report = read(files["report"])
    assert report["with_record"] == {"addresses": 2, "xian": "15", "usdc": "2"}
    assert report["ignored"] == {"addresses": 1, "xian": "9", "usdc": "0"}


def test_a_share_of_a_holder_needs_a_record(run, tmp_path, public_records):
    base = json.loads((ROOT / "contracts" / "mainnet_allocations.json").read_text())
    base["currency"]["balances"] |= {A: "11", "dao": "109611100"}
    path = tmp_path / "with-a-key.json"
    path.write_text(json.dumps(base))
    with pytest.raises(SystemExit, match=f"already contains a holder: {A}"):
        run([(A, "4", "0")], base_path=path)
    files = run([(A, "4", "1")], base_path=path, records={A: public_records[A]})
    assert load_allocation_balances(files["mainnet_allocations"])[A] == "15"


def test_five_bonuses_and_the_foundation_are_shares_before_the_holders_are_paid(run, tmp_path):
    base = json.loads((ROOT / "contracts" / "mainnet_allocations.json").read_text())
    base["currency"]["balances"] = {
        FOUNDATION: "1000000",
        "validators": "2500000",
        "dao": "107611111",
    }
    path = tmp_path / "five.json"
    path.write_text(json.dumps(base))
    files = run([(A, "111", "0")], base_path=path)
    assert load_allocation_balances(files["mainnet_allocations"]) == {
        FOUNDATION: "1000000",
        "validators": "2500000",
        "dao": "107611000",
        A: "111",
    }


def test_two_runs_and_another_order_give_the_same_bytes(run):
    rows = [(address(seed), f"{seed % 40}.{seed:03d}", str(seed % 3)) for seed in range(1, 300)]
    first = {name: path.read_bytes() for name, path in run(rows).items()}
    again = {name: path.read_bytes() for name, path in run(rows, name="again").items()}
    assert first == again
    turned = run(list(reversed(rows)), name="turned")
    for name in ("mainnet_allocations", "mainnet_account_registry", "usdc_balances"):
        old, new = json.loads(first[name]), read(turned[name])
        for document in (old, new):
            document.pop("source", None), document.pop("notes", None)
        assert old == new


def test_thirty_digits_survive(run):
    dust = "0.000000000000000000000000000001"
    files = run([(A, "20" + dust[1:], dust), (B, dust, "1")])
    balances = load_allocation_balances(files["mainnet_allocations"])
    assert balances[A] == "20" + dust[1:] and balances[B] == "10"
    assert balances["dao"] == "109611080." + "9" * 30
    assert sum(map(Fraction, balances.values())) == 111_111_111


@pytest.mark.parametrize(
    ("minimum", "message"),
    [("8.191", "does not cover"), ("0", "does not cover"), ("1e1", "plain decimal"), ("-10", "plain decimal")],
)
def test_the_top_up_covers_one_upgrade(run, minimum, message):
    with pytest.raises(SystemExit, match=message):
        run([(A, "1", "0")], minimum_xian=minimum)


def test_the_top_up_may_be_exactly_one_upgrade(run):
    files = run([(A, "1", "1"), (B, "8.192", "0")], minimum_xian="8.192")
    balances = load_allocation_balances(files["mainnet_allocations"])
    assert balances[A] == balances[B] == "8.192"
    assert read(files["report"])["top_up"]["addresses"] == 1


def test_a_higher_price_needs_a_higher_minimum(run):
    for price in ("5001", "0"):
        with pytest.raises(SystemExit, match="does not cover"):
            run([(A, "1", "0")], transition_chi=price)


def test_transition_price_must_fit_the_node_policy(run, tmp_path):
    with pytest.raises(SystemExit, match="64-bit"):
        run([(A, "10", "0")], transition_chi=2**64, minimum_xian="100000000000000000")
    assert not (tmp_path / "out").exists()


def test_the_price_of_an_upgrade_is_rounded_up():
    price = Fraction(4096, 600)
    cost = cutover._upgrade_cost(4096, 600, 10 * cutover.UNIT)
    assert Fraction(cost - 1, cutover.UNIT) < price <= Fraction(cost, cutover.UNIT)


@pytest.mark.parametrize("rates", [[0], [-500], [500.0], [True], [10**61], [], [500, 1000]])
def test_cutover_requires_one_price_the_node_can_use(run, tmp_path, rates):
    bundle = tmp_path / "bundle.json"
    entries = [
        {"name": "chi_cost", "constructor_args": {"initial_rate": rate}} for rate in rates
    ]
    bundle.write_text(json.dumps({"contracts": entries}))
    with pytest.raises(SystemExit, match="chi_cost"):
        run([(A, "0", "2")], bundle=bundle, minimum_xian="4096")
    assert not (tmp_path / "out").exists()


def test_cutover_refuses_a_missing_price_before_writing(run, tmp_path):
    bundle = tmp_path / "bundle.json"
    bundle.write_text('{"contracts":[{"name":"chi_cost","constructor_args":null}]}')
    with pytest.raises(SystemExit, match="chi_cost"):
        run([(A, "0", "2")], bundle=bundle)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    ("rate", "price"), [(1, "4096"), (10**61 - 1, "0." + "0" * 29 + "1")]
)
def test_boundary_chi_rates_still_cover_a_positive_upgrade(run, tmp_path, rate, price):
    bundle = tmp_path / "bundle.json"
    entries = [{"name": "chi_cost", "constructor_args": {"initial_rate": rate}}]
    bundle.write_text(json.dumps({"contracts": entries}))
    files = run([(A, "0", "2")], bundle=bundle, minimum_xian="4096")
    assert read(files["report"])["upgrade"]["xian"] == price


def test_the_holders_cannot_take_more_than_the_dao_has(run):
    files = run([(A, "109611111", "0")])
    assert "dao" not in load_allocation_balances(files["mainnet_allocations"])
    with pytest.raises(SystemExit, match="share of the DAO"):
        run([(A, "109611111.01", "0")])
    # The top-up counts too.
    with pytest.raises(SystemExit, match="share of the DAO"):
        run([(A, "109611111", "0"), (B, "0", "1")])


def test_output_conflict_keeps_previous_cutover_and_unrelated_files(run):
    files = run([(A, "25", "0")])
    report = files.pop("report")
    report.rename(report.with_suffix(".approved"))
    report.mkdir()
    note = report / "note"
    note.write_text("keep this")
    before = {path: path.read_bytes() for path in files.values()}
    with pytest.raises(OSError):
        run([(B, "30", "1")])
    assert {path: path.read_bytes() for path in files.values()} == before
    assert note.read_text() == "keep this"


def test_nested_cutover_directory_allows_a_second_review(run):
    files = run([(A, "20", "0")], name="reviews/new")
    allocation = files["mainnet_allocations"]
    allocation.chmod(0o600)
    rerun = run([(B, "30", "1")], name="reviews/new")
    assert load_allocation_balances(rerun["mainnet_allocations"])[B] == "30"
    if os.name != "nt":
        assert allocation.stat().st_mode & 0o777 == 0o600


def test_repeated_cutover_on_a_volume_without_hard_links(run, monkeypatch):
    def unsupported(*_):
        raise OSError("no hard links")

    run([(A, "20", "0")])
    monkeypatch.setattr(Path, "hardlink_to", unsupported)
    updated = run([(B, "30", "1")])
    assert read(updated["usdc_balances"])["balances"] == {B: "1"}


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("after_rename", [True, False])
def test_interrupted_publication_restores_the_whole_cutover(
    run, tmp_path, monkeypatch, existing, after_rename
):
    directory = tmp_path / "out"
    if existing:
        run([(A, "25", "0")])
    before = {path: path.read_bytes() for path in directory.glob("*.json")}
    replace = Path.replace

    def interrupt(source, target):
        if source.name == "usdc_balances.json":
            if after_rename:
                replace(source, target)
            raise KeyboardInterrupt
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            run([(B, "30", "1")])
    assert {path: path.read_bytes() for path in directory.iterdir()} == before
    updated = run([(B, "30", "1")])
    assert read(updated["usdc_balances"])["balances"] == {B: "1"}


def test_unfinished_launch_work_is_preserved(run, tmp_path):
    staging = tmp_path / "out" / ".xian-launch-write"
    staging.mkdir(parents=True)
    prior = staging / "report.previous"
    prior.write_text("reviewed")
    with pytest.raises(FileExistsError):
        run([(A, "30", "0")])
    assert list(staging.parent.iterdir()) == [staging]
    assert prior.read_text() == "reviewed"


def test_cutover_accepts_a_snapshot_of_the_first_block(run):
    document = snapshot([(A, "25", "0")])
    document["source"]["height"] = 1
    files = run([], raw=json.dumps(document))
    assert read(files["report"])["source"] == document["source"]


@pytest.mark.parametrize(
    "change",
    [
        {"chain_id": " "},
        {"chain_id": None},
        {"height": True},
        {"height": 0},
        {"height": 1.5},
        {"block_hash": ""},
        {"block_hash": "ab" * 31},
        {"block_hash": "xy" * 32},
    ],
)
def test_invalid_snapshot_origin_cannot_replace_a_reviewed_cutover(run, change):
    files = run([(A, "25", "0")])
    before = {name: path.read_bytes() for name, path in files.items()}
    updated = snapshot([(B, "60", "0")])
    updated["source"].update(change)
    with pytest.raises(SystemExit, match="source"):
        run([], raw=json.dumps(updated))
    assert {name: path.read_bytes() for name, path in files.items()} == before


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema": "other"}, "schema"),
        ({"extra": 1}, "fields"),
        ({"source": {"chain_id": "x"}}, "source"),
        ({"totals": {"XIAN": "6", "USDC": "0"}}, "XIAN balances add up to 5, not 6"),
        ({"totals": {"XIAN": "5", "USDC": "1"}}, "USDC balances add up to 0, not 1"),
        ({"totals": {"XIAN": "5"}}, "totals"),
        ({"balances": []}, "balances"),
        ({"balances": {A: "5"}}, "snapshot balances must be a non-empty list"),
        ({"balances": [{"address": A, "XIAN": "5"}]}, "entry"),
        ({"balances": [{"address": A, "XIAN": 5, "USDC": "0"}]}, "plain decimal"),
        ({"balances": [{"address": A, "XIAN": "5e0", "USDC": "0"}]}, "plain decimal"),
        ({"balances": [{"address": A, "XIAN": "5." + "0" * 30 + "1", "USDC": "0"}]}, "plain decimal"),
        ({"balances": [{"address": None, "XIAN": "5", "USDC": "0"}]}, "entry"),
    ],
)
def test_a_snapshot_that_does_not_reconcile_is_refused(run, change, message):
    with pytest.raises(SystemExit, match=message):
        run([], raw=json.dumps(snapshot([(A, "5", "0")]) | change))


def test_a_duplicate_address_is_refused_by_name(run):
    with pytest.raises(SystemExit, match=f"twice in the snapshot: {A}"):
        run([(A, "5", "0"), (B, "1", "0"), (A, "6", "0")])


def test_the_result_cannot_be_the_base_of_another_run(run):
    first = run([(A, "50", "0")])["mainnet_allocations"]
    with pytest.raises(SystemExit, match="already contains"):
        run([(B, "50", "0")], base_path=first, name="second")


@pytest.mark.parametrize("registered_before", [True, False])
def test_adding_records_cannot_pay_the_same_holder_twice(
    run, tmp_path, registered_before, public_records
):
    rows = [(A, "50", "0")]
    records = {A: public_records[A]}
    first = run(rows, records=records if registered_before else {})["mainnet_allocations"]
    assert load_allocation_balances(first)[A] == "50"
    with pytest.raises(SystemExit, match="already contains"):
        run(rows, records=records, base_path=first, name="second")
    assert not (tmp_path / "second").exists()


def test_report_hashes_the_exact_snapshot_that_paid_the_holders(run, tmp_path, monkeypatch):
    first = json.dumps(snapshot([(A, "50", "0")]), indent=2) + "\n"
    second = json.dumps(snapshot([(A, "60", "0")]))
    read_json = cutover.read_unique_json

    def replace_before_reading_records(path):
        if path.name == "records.json":
            (tmp_path / "snapshot.json").write_text(second)
        return read_json(path)

    monkeypatch.setattr(cutover, "read_unique_json", replace_before_reading_records)
    files = run([], raw=first, records={})
    assert (tmp_path / "snapshot.json").read_text() == second
    assert load_allocation_balances(files["mainnet_allocations"])[A] == "50"
    report = read(files["report"])
    assert report["snapshot"]["sha256"] == hashlib.sha256(first.encode()).hexdigest()


def test_a_base_with_another_supply_is_refused(run, tmp_path):
    other = tmp_path / "other.json"
    base = json.loads((ROOT / "contracts" / "mainnet_allocations.json").read_text())
    base["currency"]["balances"]["dao"] = "109611111.01"
    other.write_text(json.dumps(base))
    with pytest.raises(SystemExit, match="111111111"):
        run([(A, "50", "0")], base_path=other)


def test_the_output_builds_a_genesis_in_which_the_holders_can_upgrade(run, tmp_path, monkeypatch):
    """From the snapshot through the sync script to the state of block zero."""
    import importlib.util
    import shutil

    from xian.genesis_builder import build_bundle_network_genesis
    from xian_accounts import hybrid
    from xian_py.account_master import MasterAccountTransitionDraft

    bundle = read(ROOT / "contracts" / "contracts_mainnet.json")
    [roster] = [c["constructor_args"] for c in bundle["contracts"] if c["name"] == "validators"]
    [operator] = roster["genesis_nodes"]
    record = MasterAccountTransitionDraft("xian-mainnet-1", operator, 0).active["record"]
    rows = [(A, "50", "1"), (B, "0", "3"), ("con_pairs", "5", "0")]
    files = run(rows, records={operator: record})

    contracts = shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    for name in ("mainnet_allocations", "mainnet_account_registry"):
        shutil.copy(files[name], contracts)
    spec = importlib.util.spec_from_file_location(
        "sync_allocations", ROOT / "scripts" / "sync-mainnet-allocations.py"
    )
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    monkeypatch.setattr(sync, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync, "ALLOCATIONS_PATH", contracts / "mainnet_allocations.json")
    monkeypatch.setattr(sync, "REGISTRY_PATH", contracts / "mainnet_account_registry.json")
    monkeypatch.setattr(sync, "BUNDLE_PATH", contracts / "contracts_mainnet.json")
    monkeypatch.setattr(sys, "argv", ["sync"])
    sync.main()
    monkeypatch.setattr(sys, "argv", ["sync", "--check"])
    sync.main()

    bundle_path = contracts / "contracts_mainnet.json"
    bundle = read(bundle_path)
    [roster] = [c["constructor_args"] for c in bundle["contracts"] if c["name"] == "validators"]
    roster["genesis_consensus_keys"] = {operator: hybrid.backend().generate_keypair()[0].hex()}
    bundle_path.write_text(json.dumps(bundle))
    manifest = read(ROOT / "networks" / "mainnet" / "manifest.json")
    genesis = build_bundle_network_genesis(
        chain_id=manifest["chain_id"],
        network="mainnet",
        genesis_time=manifest["genesis"]["genesis_time"],
        runtime_features=manifest.get("runtime_features"),
        fee_policy=manifest["fee_policy"],
        contracts_dir=contracts,
    )
    state = {entry["key"]: entry["value"] for entry in genesis["abci_genesis"]["genesis"]}
    assert state["_accounts.policy"]["enrollment_open"] is True
    for holder, amount in ((A, "50"), (B, "10")):
        assert state[f"_accounts.legacy:{holder}"] is True
        balance = state[f"currency.balances:{holder}"]
        text = balance["__fixed__"] if isinstance(balance, dict) else str(balance)
        assert Fraction(text) == int(amount)
    assert f"_accounts.legacy:{operator}" not in state
    assert "currency.balances:con_pairs" not in state
