"""Interruption and verified copies of the public, regular launch files."""

import hashlib
import importlib.util
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import cutover_allocations as cutover  # noqa: E402
import launch_files  # noqa: E402

HOLDER = "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c"
PAIR = ("mainnet_allocations.json", "mainnet_account_registry.json")
CUTOVER = (*PAIR, "usdc_balances.json", "report.json")
CHECKSUMS = "cutover.sha256.json"
MARKER = ".xian-launch-write"


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "source" / "snapshot.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "schema": cutover.SCHEMA,
                "source": {"chain_id": "old", "height": 7, "block_hash": "ab" * 32},
                "totals": {"XIAN": "0", "USDC": "2"},
                "balances": [{"address": HOLDER, "XIAN": "0", "USDC": "2"}],
            }
        )
    )
    return path


@pytest.fixture
def contracts(tmp_path):
    return shutil.copytree(ROOT / "contracts", tmp_path / "contracts")


@pytest.fixture
def sync(contracts, monkeypatch):
    script = _script("sync-mainnet-allocations")
    monkeypatch.setattr(script, "REPO_ROOT", contracts.parent)
    for name in ("ALLOCATIONS_PATH", "REGISTRY_PATH", "BUNDLE_PATH"):
        monkeypatch.setattr(script, name, contracts / getattr(script, name).name)

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["sync", *map(str, args)])
        return script.main()

    return invoke


def _convert(snapshot, destination, minimum="10", transition="4096"):
    return cutover.main(
        [
            "--snapshot",
            str(snapshot),
            "--output-dir",
            str(destination),
            "--minimum-xian",
            minimum,
            "--transition-chi",
            transition,
        ]
    )


def test_refresh_an_installed_cutover_and_verify_every_copy(snapshot, tmp_path, contracts, sync):
    output = tmp_path / "cutover"
    for minimum, transition in [("10", "4096"), ("12", "4500")]:
        _convert(snapshot, output, minimum, transition)
        hashes = json.loads((output / CHECKSUMS).read_text())
        assert hashes == {name: _digest(output / name) for name in CUTOVER}
        assert sync("--cutover-dir", output) == 0
        for name in (*PAIR, CHECKSUMS):
            assert (contracts / name).read_bytes() == (output / name).read_bytes()
            assert not (contracts / name).is_symlink()
        assert sync("--check", "--cutover-dir", output) == 0
        assert sync("--check") == 0
        bundle = json.loads((contracts / "contracts_mainnet.json").read_text())
        assert bundle["account_registry"]["policy"]["transition_chi"] == int(transition)
        assert (
            json.loads((contracts / PAIR[0]).read_text())["currency"]["balances"][HOLDER] == minimum
        )


@pytest.mark.parametrize("name", CUTOVER)
def test_incomplete_or_changed_review_cannot_replace_the_draft(
    snapshot, tmp_path, contracts, sync, name
):
    output = tmp_path / "cutover"
    _convert(snapshot, output)
    reviewed = {p.name: _digest(p) for p in contracts.glob("*.json")}
    with (output / name).open("ab") as file:
        file.write(b" ")
    with pytest.raises(ValueError, match=name):
        sync("--cutover-dir", output)
    assert reviewed == {p.name: _digest(p) for p in contracts.glob("*.json")}


def test_manual_copy_of_mixed_generations_fails_even_with_a_valid_supply(
    snapshot, contracts, tmp_path, sync
):
    output = tmp_path / "cutover"
    _convert(snapshot, output)
    for name in PAIR:
        shutil.copy(output / name, contracts)
    assert sync() == 0  # Old copies without a manifest remain readable.
    assert sync("--check", "--cutover-dir", output) == 0
    _convert(snapshot, output, "12", "4500")
    shutil.copy(output / PAIR[0], contracts)
    with pytest.raises(ValueError, match=PAIR[1]):
        sync("--check", "--cutover-dir", output)
    shutil.copy(output / CHECKSUMS, contracts)
    with pytest.raises(ValueError, match=PAIR[1]):
        sync()
    validator = _script("validate-manifests")
    validator.REPO_ROOT = tmp_path
    with pytest.raises(ValueError, match=PAIR[1]):
        validator.validate_contract_bundles()


@pytest.mark.parametrize("bad", [None, "{}", "[]", '{"../outside":"abc"}'])
def test_new_install_requires_the_complete_manifest(snapshot, tmp_path, sync, bad):
    output = tmp_path / "cutover"
    _convert(snapshot, output)
    path = output / CHECKSUMS
    if bad is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(bad)
    with pytest.raises(ValueError, match=CHECKSUMS):
        sync("--cutover-dir", output)


@pytest.mark.parametrize("role", ["snapshot", "bundle", "base", "records"])
def test_cutover_refuses_an_interrupted_source(snapshot, tmp_path, contracts, role):
    records = contracts / "records.json"
    records.write_text("{}")
    path = {
        "snapshot": snapshot,
        "bundle": contracts / "contracts_mainnet.json",
        "base": contracts / PAIR[0],
        "records": records,
    }[role]
    (path.parent / MARKER).mkdir()
    args = ["--snapshot", str(snapshot), "--output-dir", str(tmp_path / "review")]
    if role != "snapshot":
        args += ["--" + role, str(path)]
    with pytest.raises(FileExistsError, match=MARKER):
        cutover.main(args)
    assert not (tmp_path / "review").exists()


def test_readers_refuse_an_interrupted_or_running_writer(sync, tmp_path, contracts):
    validator = _script("validate-manifests")
    validator.REPO_ROOT = tmp_path
    (contracts / MARKER).mkdir()
    for reader in (lambda: sync("--check"), validator.main, validator.validate_contract_bundles):
        with pytest.raises(FileExistsError, match=MARKER):
            reader()


def test_writer_cannot_change_a_set_held_for_review(contracts):
    with launch_files.read_launch_files(contracts), pytest.raises(BlockingIOError):
        launch_files.publish_documents(contracts, {"test": {}})
    assert not (contracts / "test.json").exists()


@pytest.mark.parametrize("last", [*CUTOVER, CHECKSUMS])
def test_forced_stop_after_each_rename_blocks_consumption(tmp_path, snapshot, sync, last):
    output = tmp_path / "review"
    _convert(snapshot, output)
    program = """
import os, signal, sys
from pathlib import Path
import cutover_allocations
replace = Path.replace
def stop(source, destination):
    replace(source, destination)
    if source.name == sys.argv[1]:
        os.kill(os.getpid(), signal.SIGKILL)
Path.replace = stop
cutover_allocations.main(sys.argv[2:])
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            program,
            last,
            "--snapshot",
            str(snapshot),
            "--output-dir",
            str(output),
            "--minimum-xian",
            "12",
            "--transition-chi",
            "4500",
        ],
        check=False,
        cwd=ROOT / "scripts",
        timeout=30,
    )
    assert result.returncode == -signal.SIGKILL
    with pytest.raises(FileExistsError, match=MARKER):
        sync("--cutover-dir", output)
    assert (output / MARKER / "mainnet_allocations.previous").is_file()


def test_unchanged_genesis_inputs_still_need_the_current_review(snapshot, tmp_path, sync):
    output = tmp_path / "review"
    _convert(snapshot, output)
    sync("--cutover-dir", output)
    snapshot.write_text(snapshot.read_text() + "\n")  # Only the report digest changes.
    _convert(snapshot, output)
    with pytest.raises(ValueError, match=CHECKSUMS):
        sync("--check", "--cutover-dir", output)
    sync("--cutover-dir", output)
    assert sync("--check", "--cutover-dir", output) == 0


@pytest.mark.parametrize("filename", [PAIR[1], CHECKSUMS])
def test_review_cannot_follow_a_link(snapshot, tmp_path, sync, filename):
    output = tmp_path / "review"
    _convert(snapshot, output)
    path = output / filename
    actual = path.rename(tmp_path / filename)
    path.symlink_to(actual)
    with pytest.raises(ValueError, match="regular"):
        sync("--cutover-dir", output)


def test_durable_marker_precedes_replacement_and_survives_a_failed_commit(
    snapshot, tmp_path, monkeypatch, sync
):
    output = tmp_path / "review"
    _convert(snapshot, output)
    previous = (output / PAIR[0]).read_bytes()
    marker = output / MARKER
    synced = []
    fsync = os.fsync

    def fail_commit(fd):
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode) and st.st_ino == output.stat().st_ino:
            assert marker.is_dir()
            if previous != (output / PAIR[0]).read_bytes():
                raise OSError("commit failed")
        fsync(fd)
        synced.append(st.st_ino)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail_commit)
        with pytest.raises(OSError, match="commit failed"):
            _convert(snapshot, output, "12", "4500")
    assert synced[0] == output.stat().st_ino
    assert marker.stat().st_ino in synced
    for name in (*CUTOVER, CHECKSUMS):
        assert (output / name).stat().st_ino in synced
        assert (marker / Path(name).with_suffix(".previous")).stat().st_ino in synced
    with pytest.raises(FileExistsError, match=MARKER):
        sync("--cutover-dir", output)


def test_changed_input_during_sync_cannot_change_the_verified_install(
    snapshot, tmp_path, contracts, sync, monkeypatch
):
    output = tmp_path / "review"
    _convert(snapshot, output)
    reviewed = (output / PAIR[1]).read_bytes()
    old_read = Path.read_text

    def replace_before_bundle_read(path, *args, **kwargs):
        if path.name == "contracts_mainnet.json":
            (output / PAIR[1]).write_bytes(reviewed.replace(b"4096", b"4500"))
        return old_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", replace_before_bundle_read)
    sync("--cutover-dir", output)
    assert (contracts / PAIR[1]).read_bytes() == reviewed
    assert sync("--check") == 0


def test_missing_reviewed_file_and_malformed_digests_block_install(snapshot, tmp_path, sync):
    output = tmp_path / "review"
    _convert(snapshot, output)
    manifest = output / CHECKSUMS
    hashes = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**hashes, "report.json": True}))
    with pytest.raises(ValueError, match="SHA-256"):
        sync("--cutover-dir", output)
    manifest.write_text(json.dumps(hashes))
    (output / PAIR[1]).unlink()
    with pytest.raises(ValueError, match=PAIR[1]):
        sync("--cutover-dir", output)


def test_in_place_cutover_sync_can_refresh_its_own_checksums(snapshot, contracts, sync):
    _convert(snapshot, contracts)
    assert sync("--cutover-dir", contracts) == 0
    assert sync("--check", "--cutover-dir", contracts) == 0
    _convert(snapshot, contracts, "12", "4500")
    assert sync() == 0
    assert sync("--check", "--cutover-dir", contracts) == 0


def test_unset_review_directory_cannot_silently_select_the_cwd(
    snapshot, tmp_path, monkeypatch, sync
):
    output = tmp_path / "review"
    _convert(snapshot, output)
    monkeypatch.chdir(output)
    with pytest.raises(SystemExit) as failure:
        sync("--cutover-dir", "")
    assert failure.value.code == 2


def test_install_preserves_existing_files_on_a_checksum_conflict(
    snapshot, tmp_path, sync, contracts
):
    output = tmp_path / "review"
    _convert(snapshot, output)
    before = {path.name: _digest(path) for path in contracts.glob("*.json")}
    target = tmp_path / "owned"
    target.write_text("unchanged")
    link = contracts / CHECKSUMS
    link.symlink_to(target)
    with pytest.raises(OSError, match="regular"):
        sync("--cutover-dir", output)
    assert link.is_symlink() and target.read_text() == "unchanged"
    assert before == {path.name: _digest(path) for path in contracts.glob("*.json") if path != link}
