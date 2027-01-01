"""From the export of an old node to the snapshot that the cutover tool reads."""

import hashlib
import json
import sys
from pathlib import Path

import pytest
from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import cutover_allocations  # noqa: E402
import old_chain_snapshot  # noqa: E402

ALICE, BOB, CAROL = (bytes(SigningKey(bytes([n]) * 32).verify_key).hex() for n in (1, 2, 3))
APP_HASH, BLOCK_HASH = "ab" * 32, "cd" * 32
HEIGHT = 5_000_000


def fixed(text):
    return {"__fixed__": text}


STATE = {
    "con_pairs.__code__": "source",
    "con_pairs.__developer__": ALICE,
    "con_pairs.__owner__": None,
    "con_usdc.__code__": "source",
    "con_usdc.balances:" + ALICE: fixed("3.25"),
    "con_usdc.balances:con_pairs": 40,
    f"con_usdc.balances:{ALICE}:con_pairs": 1000,
    "currency.__code__": 'source with "quotes", [brackets] and {braces} \u00fc',
    "currency.balances:" + ALICE: fixed("1000000.000000000000000000000000000001"),
    "currency.balances:" + BOB: {"__big_int__": "110110711"},
    "currency.balances:con_pairs": fixed("200"),
    "currency.balances:masternodes": 100,
    "currency.balances:spent": 0,
    "currency.balances:team_lock": 100,
    f"currency.balances:{ALICE}:con_pairs": fixed("9.5"),
    "currency.balances:" + CAROL: 0,
    "currency.metadata:total_supply": fixed("111111111.1"),
    "currency.streams:dao:begins": {"__time__": [2024, 1, 1, 0, 0, 0, 0]},
    "currency.streams:dao:claimed": fixed("7.5"),
    "currency.streams:dao:closes": {"__time__": [2030, 1, 1, 0, 0, 0, 0]},
    "currency.streams:dao:rate": fixed("0.25"),
    "currency.streams:dao:receiver": "dao",
    "currency.streams:dao:sender": "team_lock",
    "currency.streams:dao:status": "active",
    "currency.streams:done:status": "finalized",
    "masternodes.__code__": "source",
    "masternodes.holdings:" + BOB: 60,
    "masternodes.holdings:" + CAROL: 30,
}


def write_export(path, state=STATE, *, nonces=(), **changes):
    """The bytes that export_state.py of the old node writes."""
    document = {
        "hash": APP_HASH,
        "number": HEIGHT,
        "origin": {"signature": "", "sender": ""},
        "genesis": [{"key": k, "value": v} for k, v in sorted(state.items()) if v is not None],
        "nonces": [{"key": key, "value": value} for key, value in nonces],
    } | changes
    document = {key: value for key, value in document.items() if value is not None}
    path.write_text(json.dumps(document, separators=(",", ":")))
    return path


def write_block(path, **changes):
    header = {
        "chain_id": "old-chain",
        "height": str(HEIGHT + 1),
        "last_block_id": {"hash": BLOCK_HASH.upper()},
        "app_hash": APP_HASH.upper(),
    } | changes
    path.write_text(
        json.dumps({"jsonrpc": "2.0", "id": -1, "result": {"block": {"header": header}}})
    )
    return path


@pytest.fixture
def run(tmp_path):
    def run(state=STATE, *, block=None, arguments=(), name="out", **changes):
        export = write_export(tmp_path / "exported_state.json", state, **changes)
        old_chain_snapshot.main(
            [
                *("--export", str(export)),
                *(
                    "--next-block",
                    str(write_block(tmp_path / "block.json", **(block or {}))),
                ),
                *("--usdc-contract", "con_usdc"),
                *("--output-dir", str(tmp_path / name)),
                *arguments,
            ]
        )
        return [
            json.loads((tmp_path / name / f"{file}.json").read_text())
            for file in ("snapshot", "snapshot_report")
        ]

    return run


def test_the_cutover_tool_reads_the_snapshot(run, tmp_path):
    run()
    source, holders = cutover_allocations.load_snapshot(tmp_path / "out" / "snapshot.json")
    assert source == {
        "chain_id": "old-chain",
        "height": HEIGHT,
        "block_hash": BLOCK_HASH,
    }
    held = {name: cutover_allocations.text(row["XIAN"]) for name, row in holders.items()}
    assert held == {
        ALICE: "1000000.000000000000000000000000000001",
        BOB: "110110771",  # with the deposit
        CAROL: "30",
        "con_pairs": "200",
        "masternodes": "10",  # what belongs to nobody
        "team_lock": "100",
    }
    assert {n: r["USDC"] for n, r in holders.items() if r["USDC"]} == {
        ALICE: 325 * 10**28,
        "con_pairs": 40 * 10**30,
    }


def test_the_report_names_what_somebody_has_to_decide(run):
    _, report = run()
    assert report["contracts"] == [
        {
            "name": "con_pairs",
            "deployed": True,
            "owner": None,
            "developer": ALICE,
            "XIAN": "200",
            "USDC": "40",
        },
        {
            "name": "masternodes",
            "deployed": True,
            "owner": None,
            "developer": None,
            "XIAN": "10",
            "USDC": "0",
        },
        {
            "name": "team_lock",
            "deployed": False,
            "owner": None,
            "developer": None,
            "XIAN": "100",
            "USDC": "0",
        },
    ]
    assert report["masternode_deposits"] == {BOB: "60", CAROL: "30"}
    assert [stream["id"] for stream in report["active_streams"]] == ["dao"]
    assert report["active_streams"][0]["claimed"] == {"__fixed__": "7.5"}
    assert report["approvals_not_carried"] == {"XIAN": 1, "USDC": 1}


def test_unwrapped_fractional_stream_values_are_reported_exactly(run):
    _, report = run(STATE | {"currency.streams:dao:rate": 0.1, "currency.streams:dao:claimed": 0.25})
    [stream] = report["active_streams"]
    assert (stream["rate"], stream["claimed"]) == ("0.1", "0.25")


def test_the_supply_is_compared_with_the_new_one(run):
    _, report = run()
    assert report["supply"] == {
        "balances": "111111111.000000000000000000000000000001",
        "stated_by_the_contract": "111111111.1",
        "new_network": "111111111",
        "balances_minus_new": "0.000000000000000000000000000001",
    }
    assert report["negative_balances"] == {"XIAN": {}, "USDC": {}}


def test_a_negative_balance_is_named_and_left_out(run):
    snapshot, report = run(STATE | {"currency.balances:con_bug": fixed("-5")})
    assert report["negative_balances"] == {"XIAN": {"con_bug": "-5"}, "USDC": {}}
    assert "con_bug" not in [row["address"] for row in snapshot["balances"]]
    assert report["supply"]["balances"] == "111111106.000000000000000000000000000001"


def test_refunding_deposits_does_not_change_the_source_for_a_second_conversion(tmp_path):
    state = old_chain_snapshot.read_export(write_export(tmp_path / "export.json"), "con_usdc")
    source = {"chain_id": "old-chain", "height": HEIGHT, "block_hash": BLOCK_HASH}
    first = old_chain_snapshot.convert(state, source)
    assert old_chain_snapshot.convert(state, source) == first


def test_the_native_ledger_is_not_a_usdc_contract(run):
    with pytest.raises(SystemExit, match="USDC contract"):
        run(arguments=["--usdc-contract", "currency"])


@pytest.mark.parametrize("held", [0, None])
def test_zero_or_no_deposits_leave_the_escrow_intact(run, held):
    _, report = run(STATE | {"masternodes.holdings:" + owner: held for owner in (BOB, CAROL)})
    escrow = next(row for row in report["contracts"] if row["name"] == "masternodes")
    assert escrow["XIAN"] == "100"


def test_two_nodes_get_the_same_snapshot_when_only_the_order_of_nonces_differs(run, tmp_path):
    nonces = [(ALICE, 4), (BOB, 7)]
    _, first = run(nonces=nonces, name="a")
    _, second = run(nonces=nonces[::-1], name="b")
    assert (tmp_path / "a/snapshot.json").read_bytes() == (
        tmp_path / "b/snapshot.json"
    ).read_bytes()
    assert first["export"]["state_sha256"] == second["export"]["state_sha256"]
    assert first["export"]["sha256"] != second["export"]["sha256"]
    _, third = run(STATE | {"con_pairs.reserves": 1}, name="c")
    assert third["export"]["state_sha256"] != first["export"]["state_sha256"]


def test_the_export_hash_is_the_one_of_the_file(run, tmp_path):
    _, report = run()
    data = (tmp_path / "exported_state.json").read_bytes()
    assert report["export"]["sha256"] == hashlib.sha256(data).hexdigest()
    run(arguments=["--sha256", report["export"]["sha256"]])
    with pytest.raises(SystemExit, match="another SHA-256"):
        run(arguments=["--sha256", "00" * 32])


def test_empty_export_pin_cannot_replace_the_reviewed_snapshot(run, tmp_path):
    run()
    files = list((tmp_path / "out").glob("*.json"))
    before = {path: path.read_bytes() for path in files}
    changed = STATE | {"currency.balances:" + ALICE: 100}
    with pytest.raises(SystemExit, match="another SHA-256"):
        run(changed, arguments=["--sha256", ""])
    assert {path: path.read_bytes() for path in files} == before


def test_report_conflict_cannot_replace_the_previous_snapshot(run, tmp_path):
    run()
    report = tmp_path / "out" / "snapshot_report.json"
    report.rename(report.with_suffix(".approved"))
    report.mkdir()
    snapshot = tmp_path / "out" / "snapshot.json"
    before = snapshot.read_bytes()
    with pytest.raises(OSError):
        run(STATE | {"currency.balances:" + ALICE: 100})
    assert snapshot.read_bytes() == before
    assert report.is_dir()


def test_the_size_of_the_pieces_read_does_not_matter(run, monkeypatch):
    expected = run()
    # Every place of the file is the end of a piece once, also inside of a number.
    for size in range(1, 100):
        monkeypatch.setattr(old_chain_snapshot, "PIECE", size)
        assert run() == expected


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"number": None}, "names no height"),
        ({"hash": None}, "names no height"),
        ({"number": 0}, "names no height"),
        ({"hash": ""}, "names no height"),
        ({"number": [HEIGHT - 1, HEIGHT]}, "height"),
        ({"hash": [APP_HASH]}, "hash"),
        ({"block": {"height": str(HEIGHT)}}, f"block {HEIGHT + 1}"),
        ({"block": {"app_hash": "00" * 32}}, "another state"),
        ({"block": {"chain_id": ""}}, "chain_id"),
        ({"block": {"last_block_id": {"hash": "cd"}}}, "block_hash"),
        ({"block": {"last_block_id": None}}, "next block"),
        ({"block": {"app_hash": None}}, "another state"),
        ({"hash": True}, "names no height"),
    ],
)
def test_the_height_must_be_proven_by_the_next_block(run, change, message):
    with pytest.raises(SystemExit, match=message):
        run(**change)


def test_block_two_proves_the_first_block(run):
    snapshot, _ = run(number=1, block={"height": "2"})
    assert snapshot["source"]["height"] == 1


@pytest.mark.parametrize("change", [{"result": {}}, {"error": {"code": -1}}])
def test_a_failed_rpc_call_cannot_prove_the_cutover_height(tmp_path, change):
    state = old_chain_snapshot.read_export(write_export(tmp_path / "export.json"), "con_usdc")
    response = json.loads(write_block(tmp_path / "block.json").read_text())
    response.update(change)
    with pytest.raises(ValueError, match="next block"):
        old_chain_snapshot.prove_height(state, response)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"currency.balances:" + ALICE: fixed("0." + "0" * 30 + "1")}, "30 places"),
        ({"currency.balances:" + ALICE: "12"}, "is no amount"),
        ({"currency.balances:" + ALICE: True}, "is no amount"),
        ({"currency.balances:" + ALICE: fixed(True)}, "is no amount"),
        ({"currency.balances:" + ALICE: fixed(None)}, "is no amount"),
        ({"masternodes.holdings:" + BOB: {"__big_int__": False}}, "is no amount"),
        ({"con_usdc.balances:" + ALICE: fixed([0, [1], 0])}, "is no amount"),
        ({"currency.balances:" + ALICE: fixed("NaN")}, "is no amount"),
        ({"currency.balances:" + ALICE: fixed("ten")}, "is no amount"),
        ({"currency.balances:a:b:c": 1}, "a:b:c"),
        ({"masternodes.holdings:" + BOB: 71}, "more than masternodes holds"),
        ({"masternodes.holdings:" + BOB: fixed("-0.25")}, "negative deposit"),
        ({"con_usdc.__code__": None}, "con_usdc is not deployed"),
    ],
)
def test_a_state_that_cannot_be_carried_exactly_is_refused(run, change, message):
    with pytest.raises(SystemExit, match=message):
        run(STATE | change)


def test_damaged_files_are_refused(run, tmp_path):
    export = write_export(tmp_path / "x.json").read_text()
    entries = [{"key": "a.b", "value": 1}] * 2
    head = {"hash": APP_HASH, "number": 1}
    broken = [
        (export[:-20], "ends too early"),
        (export + "{}", "after the end"),
        (export.replace('"genesis"', '"other"'), "no list named genesis"),
        (export.replace('"number":', '"hash":'), "twice"),
        (export[1:], "is no export"),
        (json.dumps(head | {"genesis": entries}), "not sorted"),
        (json.dumps(head | {"genesis": entries[0]}), "list named genesis"),
        (json.dumps(head | {"genesis": [[1]]}), "key and a value"),
        (json.dumps(head | {"genesis": [{"key": "a.b"}]}), "key and a value"),
    ]
    for content, message in broken:
        path = tmp_path / "broken.json"
        path.write_text(content)
        with pytest.raises(ValueError, match=message):
            old_chain_snapshot.read_export(path, "con_usdc")


def test_a_float_of_an_old_contract_keeps_its_digits(run):
    export_state = STATE | {"currency.balances:" + CAROL: 0.1}
    snapshot, _ = run(export_state)
    [carol] = [row for row in snapshot["balances"] if row["address"] == CAROL]
    assert carol["XIAN"] == "30.1"


def test_snapshot_report_and_snapshot_are_verified_together(run, tmp_path):
    run()
    output = tmp_path / "out"
    snapshot = output / "snapshot.json"
    checksums = json.loads((output / "snapshot.sha256.json").read_text())
    assert checksums == {
        name: hashlib.sha256((output / name).read_bytes()).hexdigest()
        for name in ("snapshot.json", "snapshot_report.json")
    }
    cutover_allocations.load_snapshot(snapshot)
    for name in checksums:
        path = output / name
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with pytest.raises(ValueError, match=name):
            cutover_allocations.load_snapshot(snapshot)
        path.write_bytes(original)
