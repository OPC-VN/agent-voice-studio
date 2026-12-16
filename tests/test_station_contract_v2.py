import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import STATION_REL, last_json
from voice_studio import _env, cli, doctor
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
    assert _env.resolve_station() == (str(engine.parent), "OMNIVOICE_DIR")
    assert "VOICE_STATION" in capsys.readouterr().err
    monkeypatch.delenv("OMNIVOICE_DIR")
    assert _env.resolve_station() == (str(local), "studio.local.json")
    config.unlink()
    assert _env.resolve_station() == (str(tmp_path / "workspaces" / STATION_REL), "opcos")
    monkeypatch.delenv("OPCOS_ROOT")
    assert _env.resolve_station() == (str(checkout / "workspaces"), "workspaces")


@pytest.mark.parametrize("var", ["VOICE_STATION", "OMNIVOICE_DIR"])
def test_stale_legacy_exits_two(tmp_path, monkeypatch, capsys, var):
    monkeypatch.setenv(var, str(tmp_path / "missing"))
    assert cli.main(["doctor", "--json"]) == 2
    out, err = capsys.readouterr()
    assert "WS_STALE_LEGACY_ENV" in last_json(out)["error"]
    assert var in err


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
