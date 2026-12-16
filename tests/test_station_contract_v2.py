import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import STATION_REL, last_json
from voice_studio import _env, cli, doctor, worker
from voice_studio.contract import ContractError, StationMissing


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "workspace.station.json"
RESOLVER = ROOT / "scripts/station_resolve.py"


def dump(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    repo = tmp_path / "clone"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: fixture\n", encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(repo))
    return repo


@pytest.fixture
def engine_override(tmp_path, monkeypatch):
    engine = tmp_path / "old-station" / "omnivoice"
    engine.mkdir(parents=True)
    monkeypatch.setenv("OMNIVOICE_DIR", str(engine))
    return engine


def test_engine_variable_station_parity(checkout, engine_override):
    resolver = checkout / "scripts" / RESOLVER.name
    resolver.parent.mkdir()
    shutil.copyfile(RESOLVER, resolver)
    shutil.copyfile(MANIFEST, checkout / MANIFEST.name)
    slots = {"profiles": "profiles", "music": "music/library", "out": "out"}
    for base in (checkout / "workspaces", engine_override):
        for relative in slots.values():
            (base / relative).mkdir(parents=True)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("OPCOS_", "WS_"))}
    env["PYTHONIOENCODING"] = "utf-8"

    def resolve(*args):
        result = subprocess.run(
            [sys.executable, "-B", str(resolver), *args], cwd=checkout, env=env,
            capture_output=True, encoding="utf-8", timeout=30,
        )
        assert result.returncode == 0, result.stderr
        assert len(result.stdout.splitlines()) == 1
        return Path(result.stdout.strip())

    root = resolve("root")
    actual_slots = {slot: resolve("slot", slot) for slot in slots}
    assert (root, actual_slots) == (
        Path(_env.resolve_station()[0]),
        {slot: checkout / "workspaces" / relative for slot, relative in slots.items()},
    )
    assert root == checkout / "workspaces"


@pytest.mark.parametrize("source", [None, "VOICE_STATION", _env.STATION_ENV, "--station"])
def test_engine_override_respects_station_source(checkout, engine_override, source, monkeypatch):
    station = checkout / "workspaces"
    station.mkdir()
    if source and source != "--station":
        monkeypatch.setenv(source, str(station))
    with _env.station_override(station if source == "--station" else None):
        assert Path(_env.engine_dir()) == (station / "omnivoice" if source else engine_override)


def test_engine_override_yields_to_selected_entity(checkout, engine_override):
    station = checkout / "entity-station"
    station.mkdir()
    dump(checkout / "studio.local.json", {"entities": {"fixture": str(station)}})
    dump(station / "station.json", {"engine_dir": "custom-engine"})
    assert Path(_env.engine_dir(entity="fixture")) == station / "custom-engine"


def test_worker_engine_flag_sets_engine_without_selecting_station(checkout, engine_override, monkeypatch, capsys):
    monkeypatch.delenv("OMNIVOICE_DIR")
    monkeypatch.setattr(worker, "handle_request", lambda req, state: {
        "engine": _env.engine_dir(), "station": _env.station_dir(), "quit": True,
    })
    monkeypatch.setattr(worker, "unload_all", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker.engine, "apply_offline_env", lambda: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}\n"))
    assert worker.main(["--omnivoice-dir", str(engine_override)]) == 0
    result = last_json(capsys.readouterr().out)
    assert result == {"engine": str(engine_override), "station": str(checkout / "workspaces"), "quit": True}


def test_engine_reminder_once_on_normal_command(checkout, engine_override, capsys):
    (checkout / "workspaces" / "profiles").mkdir(parents=True)
    assert cli.main(["profiles", "list", "--json"]) == 0
    assert cli.main(["profiles", "list", "--json"]) == 0
    out, err = capsys.readouterr()
    assert err.splitlines().count(f"WS_AGENT_VOICE_STUDIO={engine_override.parent}") == 1
    assert "OMNIVOICE_DIR" in err and "engine" in err and "không chọn trạm" in err
    assert "OMNIVOICE_DIR" not in out


@pytest.mark.parametrize("source", ["VOICE_STATION", _env.STATION_ENV, "--station"])
def test_selected_station_suppresses_engine_reminder(checkout, engine_override, source, monkeypatch, capsys):
    args = ["doctor", "--json"]
    if source == "--station":
        args.append(f"--station={checkout}")
    else:
        monkeypatch.setenv(source, str(checkout))
    monkeypatch.setattr(doctor, "engine_checks", lambda: [])
    cli.main(args)
    out, err = capsys.readouterr()
    assert "env-name" not in last_json(out)["warnings"]
    assert f"WS_AGENT_VOICE_STUDIO={engine_override.parent}" not in err


def test_selected_entity_suppresses_engine_reminder(checkout, engine_override, capsys):
    dump(checkout / "studio.local.json", {"entities": {"fixture": str(checkout)}})
    assert _env.resolve_station(entity="fixture")[0] == str(checkout)
    assert _env.engine_env_parent() == engine_override.parent
    assert _env.engine_env_parent(entity="fixture") is None
    _env.note_engine_env(entity="fixture")
    assert capsys.readouterr().err == ""


def test_engine_variable_not_a_second_station_in_doctor(checkout, engine_override, monkeypatch, capsys):
    (checkout / "workspaces" / "profiles").mkdir(parents=True)
    monkeypatch.setattr(doctor, "engine_checks", lambda: [])
    assert cli.main(["doctor", "--json"]) == 0
    out, err = capsys.readouterr()
    checks = {check["name"]: check for check in last_json(out)["checks"]}
    assert checks["two-sources"]["level"] == "ok"
    assert checks["env-name"]["level"] == "warn"
    assert "không chọn trạm" in checks["env-name"]["detail"]
    assert f"WS_AGENT_VOICE_STUDIO={engine_override.parent}" in checks["env-name"]["hint"]
    assert err.splitlines().count(f"WS_AGENT_VOICE_STUDIO={engine_override.parent}") == 1


def test_init_stops_if_engine_parent_is_an_existing_station(checkout, engine_override, capsys):
    marker = engine_override.parent / "station.json"
    dump(marker, {"fixture": True})
    before = set(checkout.parent.rglob("*"))
    assert cli.main(["init", "--yes", "--json"]) == 2
    out, err = capsys.readouterr()
    assert f"WS_AGENT_VOICE_STUDIO={engine_override.parent}" in err
    assert "WS_ENGINE_PARENT_STATION" in last_json(out)["error"]
    assert set(checkout.parent.rglob("*")) == before
    assert json.loads(marker.read_text(encoding="utf-8")) == {"fixture": True}


@pytest.mark.parametrize("path_key", ["station", "station_path"])
def test_init_reuses_recorded_engine_parent(checkout, engine_override, path_key, capsys):
    station = engine_override.parent
    dump(station / "station.json", {"fixture": True})
    config = {path_key: str(station)}
    if path_key == "station":
        config["mode"] = "separate"
    dump(checkout / "studio.local.json", config)
    assert cli.main(["init", "--yes", "--existing", "--json"]) == 0
    result = last_json(capsys.readouterr().out)
    assert (result["mode"], result["station"]) == ("separate", str(station))
    assert not (checkout / "workspaces").exists()


def test_init_can_reuse_engine_parent_at_default_target(checkout, monkeypatch, capsys):
    station = checkout / "workspaces"
    engine = station / "omnivoice"
    engine.mkdir(parents=True)
    dump(station / "station.json", {})
    monkeypatch.setenv("OMNIVOICE_DIR", str(engine))
    assert cli.main(["init", "--yes", "--dry-run", "--json"]) == 0
    assert last_json(capsys.readouterr().out)["station"] == str(station)


def test_missing_engine_override_does_not_block_station_resolution(checkout, tmp_path, monkeypatch, capsys):
    missing = tmp_path / "missing" / "omnivoice"
    monkeypatch.setenv("OMNIVOICE_DIR", str(missing))
    monkeypatch.setattr(doctor, "engine_checks", lambda: [])
    assert _env.resolve_station() == (str(checkout / "workspaces"), "workspaces")
    with pytest.raises(ContractError, match="WS_STALE_ENGINE_DIR") as exc:
        _env.engine_dir()
    assert "OMNIVOICE_DIR" in str(exc.value) and str(missing) in str(exc.value)

    assert cli.main(["doctor", "--json"]) == 3
    out, err = capsys.readouterr()
    result = last_json(out)
    assert result["station"] == str(checkout / "workspaces")
    assert "WS_STALE_ENGINE_DIR" in result["errors"]
    assert "WS_STALE_LEGACY_ENV" not in err
    check = next(check for check in result["checks"] if check["name"] == "WS_STALE_ENGINE_DIR")
    assert check["level"] == "error" and str(missing) in check["detail"] and "OMNIVOICE_DIR" in check["hint"]


def test_packaged_and_checkout_manifests_declare_only_station_envs():
    packaged = ROOT / "voice_studio" / "_data" / MANIFEST.name
    data = MANIFEST.read_bytes()
    assert packaged.read_bytes() == data
    assert json.loads(data)["legacy_envs"] == ["VOICE_STATION"]


def test_skill_resolver_matches_shared_template():
    relative = Path("system/opcos-plugin/skills/create-repo/assets/station_resolve.py.tmpl")
    for parent in ROOT.parents:
        try:
            raw = (parent / relative).read_bytes()
        except OSError:
            continue
        break
    else:
        pytest.skip("shared station resolver template is unreadable")
    assert hashlib.sha256(RESOLVER.read_bytes().replace(b"\r\n", b"\n")).digest() == hashlib.sha256(
        raw.replace(b"\r\n", b"\n")
    ).digest()


def test_resolution_precedence(checkout, tmp_path, monkeypatch, fake_ws_resolver, capsys):
    first, preferred, entity, legacy, engine, local = (
        tmp_path / name for name in ("explicit", "preferred", "entity", "legacy", "engine", "local")
    )
    legacy.mkdir()
    engine.mkdir()
    fake_ws_resolver()
    monkeypatch.setenv("OPCOS_ROOT", str(tmp_path))
    monkeypatch.setenv(_env.STATION_ENV, str(preferred))
    monkeypatch.setenv("VOICE_STATION", str(legacy))
    monkeypatch.setenv("OMNIVOICE_DIR", str(engine))
    config = checkout / "studio.local.json"
    dump(config, {"station": str(local), "entities": {"fixture": str(entity)}})
    assert _env.resolve_station(first, entity="fixture") == (str(first), "--station")
    assert _env.resolve_station(entity="fixture") == (str(preferred), _env.STATION_ENV)
    monkeypatch.delenv(_env.STATION_ENV)
    assert _env.resolve_station(entity="fixture") == (str(entity), "studio.local.json")
    assert _env.resolve_station() == (str(legacy), "VOICE_STATION")
    monkeypatch.delenv("VOICE_STATION")
    assert _env.resolve_station() == (str(local), "studio.local.json")
    assert "VOICE_STATION" in capsys.readouterr().err
    config.unlink()
    assert _env.resolve_station() == (str(tmp_path / "workspaces" / STATION_REL), "opcos")
    monkeypatch.delenv("OPCOS_ROOT")
    assert _env.resolve_station() == (str(checkout / "workspaces"), "workspaces")


def test_stale_legacy_exits_two(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOICE_STATION", str(tmp_path / "missing"))
    assert cli.main(["doctor", "--json"]) == 2
    out, err = capsys.readouterr()
    assert "WS_STALE_LEGACY_ENV" in last_json(out)["error"]
    assert "VOICE_STATION" in err


@pytest.mark.parametrize("cache", [
    ".claude/plugins/cache", ".codex/plugins", ".gemini/config/plugins", "site-packages",
])
def test_cached_checkout_has_no_standalone(cache, tmp_path, monkeypatch, capsys):
    repo = tmp_path / cache / "copy"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(repo))
    assert _env.resolve_station() == (None, "unset")
    with pytest.raises(StationMissing, match="WS_STATION_UNSET"):
        _env.station_dir()
    assert cli.main(["doctor", "--json"]) == 3
    assert "WS_STATION_UNSET" in last_json(capsys.readouterr().out)["error"]
    assert not (repo / "workspaces").exists()


@pytest.mark.parametrize("source", ["--station", "WS_AGENT_VOICE_STUDIO"])
def test_rejects_install_cache_as_station_target(source, tmp_path, monkeypatch, capsys):
    target = tmp_path / ".claude/plugins/cache/fixture/station"
    target.mkdir(parents=True)
    args = ["doctor", "--json"]
    if source == "--station":
        args.extend(["--station", str(target)])
    else:
        monkeypatch.setenv(source, str(target))

    assert cli.main(args) == 3
    result = last_json(capsys.readouterr().out)
    assert result["code"] == 3
    assert result["error"].startswith("WS_STATION_UNSET:")


@pytest.mark.parametrize("stdout", [
    "relative\n",
    "multiple",
    "",
    pytest.param("/no-drive\n", marks=pytest.mark.skipif(os.name != "nt", reason="đường thiếu ổ Windows")),
])
def test_rejects_non_absolute_or_non_single_line(tmp_path, monkeypatch, capsys, stdout):
    script = tmp_path / "system/operations/lib/ws_resolve.py"
    script.parent.mkdir(parents=True)
    if stdout == "multiple":
        stdout = f"{tmp_path}\n{tmp_path}\n"
    script.write_text(f"import sys\nsys.stdout.write({stdout!r})\n", encoding="utf-8")
    monkeypatch.setenv("OPCOS_ROOT", str(tmp_path))
    assert cli.main(["doctor", "--json"]) == 2
    out, _ = capsys.readouterr()
    assert "đúng một dòng đường tuyệt đối" in last_json(out)["error"]
    assert "đúng một dòng đường tuyệt đối" in doctor.opcos_check("unset")["detail"]


def test_doctor_prints_changed_opcos_destination(tmp_path, monkeypatch, fake_ws_resolver, capsys):
    monkeypatch.setenv("OPCOS_ROOT", str(tmp_path))
    monkeypatch.setattr(doctor, "engine_checks", lambda: [])
    monkeypatch.setattr(doctor, "samples_check", lambda: {"name": "samples", "level": "ok",
                                                          "detail": "fixture", "hint": None})
    for relative in (STATION_REL, "_STUDIOS/fixture-moved"):
        fake_ws_resolver(destination=relative)
        target = tmp_path / "workspaces" / relative
        target.mkdir(parents=True)
        dump(target / "station.json", {})
        assert cli.main(["doctor", "--json"]) in (0, 3)
        out, err = capsys.readouterr()
        assert f"{target} (nguồn: opcos)" in err
        result = last_json(out)
        assert result["station"] == str(target)
        assert any(check["name"] == "opcos-station" and check["detail"] == str(target)
                   for check in result["checks"])


@pytest.mark.parametrize(("mutation", "error", "label"), [
    ("missing", ContractError, "WS_BAD_MANIFEST"),
    ("invalid", ContractError, "WS_BAD_MANIFEST"),
    ("duplicate", ContractError, "WS_BAD_MANIFEST"),
    ("outside", ContractError, "WS_SLOT_OUTSIDE_STATION"),
    ("missing-slot", StationMissing, "WS_SLOT_MISSING"),
])
def test_mutated_station_contract(tmp_path, monkeypatch, mutation, error, label):
    path = tmp_path / MANIFEST.name
    monkeypatch.setattr(_env, "station_manifest_path", lambda: path)
    monkeypatch.setenv(_env.STATION_ENV, str(tmp_path))
    if mutation == "invalid":
        path.write_text("{", encoding="utf-8")
    elif mutation == "duplicate":
        path.write_text('{"version": 2, "version": 2}', encoding="utf-8")
    elif mutation in {"outside", "missing-slot"}:
        shutil.copyfile(MANIFEST, path)
        if mutation == "outside":
            dump(tmp_path / "station.json", {"slots": {"music": "../outside"}})
    with pytest.raises(error, match=label):
        _env.resolve_slot("music")
    assert not (tmp_path / "music").exists()


def test_undeclared_slot_exits_three(tmp_path, monkeypatch):
    path = tmp_path / MANIFEST.name
    doc = json.loads(MANIFEST.read_text(encoding="utf-8"))
    del doc["slots"]["archive"]
    dump(path, doc)
    monkeypatch.setattr(_env, "station_manifest_path", lambda: path)
    monkeypatch.setenv(_env.STATION_ENV, str(tmp_path))
    (tmp_path / "archive").mkdir()

    with pytest.raises(StationMissing, match="^WS_SLOT_MISSING: chưa khai slot archive$") as exc:
        _env.resolve_slot("archive")
    assert exc.value.code == 3


def test_slot_precedence_and_legacy_keys(tmp_path, monkeypatch):
    monkeypatch.setenv(_env.STATION_ENV, str(tmp_path))
    path = tmp_path / "station.json"
    dump(path, {"bgm_dir": "old-music", "profiles_dir": "old-profiles"})
    assert _env.bgm_dir() == str(tmp_path / "old-music")
    assert _env.profiles_dir() == str(tmp_path / "old-profiles")
    dump(path, {"bgm_dir": "old-music", "slots": {"music": "custom/library", "out": "custom/out"}})
    assert _env.bgm_dir() == str(tmp_path / "custom/library")
    assert _env.music_dir() == str(tmp_path / "custom")
    assert _env.work_dir() == str(tmp_path / "custom/out")
    monkeypatch.setenv("VOICE_BGM_DIR", str(tmp_path / "legacy"))
    assert _env.bgm_dir() == str(tmp_path / "legacy")
    monkeypatch.setenv(_env.STATION_ENV + "__SLOT_MUSIC", str(tmp_path / "preferred"))
    assert _env.bgm_dir() == str(tmp_path / "preferred")


@pytest.mark.parametrize(("key", "relative"), [("music", "music/library"), ("profiles", "profiles")])
def test_skill_resolver_prints_slot(key, relative, tmp_path):
    target = tmp_path / relative
    target.mkdir(parents=True)
    result = subprocess.run(
        [sys.executable, "-B", str(RESOLVER), "slot", key, "--station", str(tmp_path)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [str(target)]
