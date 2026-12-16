"""Vận hành trạm: `export --personal` / `import` (chuyển máy), `backup`, `migrate --to separate`,
`update` (git pull --ff-only), `doctor` phần F17, và hook pre-commit của chế độ embedded.

Không có mạng: `update` chạy trên một "origin" là repo git trần trong thư mục tạm.
"""
import contextlib
import hashlib
import json
import ntpath
import os
import posixpath
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from conftest import STATION_REL, last_json
from voice_studio import _env, cli, doctor, precommit, station

pytestmark = pytest.mark.usefixtures("default_ws_resolver")

HAS_GIT = shutil.which("git") is not None
GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")


def git(cwd, *args, check=True):
    env = dict(os.environ, **GIT_ENV)
    return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "core.hooksPath=",
                           *args], cwd=str(cwd), env=env, capture_output=True, text=True,
                          check=check, timeout=60)


@pytest.fixture
def live(tmp_path):
    """Trạm có dữ liệu cá nhân GIẢ + đủ loại rác không được vào gói."""
    st = tmp_path / "st"
    v = st / "omnivoice" / "voices"
    v.mkdir(parents=True)
    (v / "demo.wav").write_bytes(b"RIFF")
    (v / "demo.txt").write_text("lời mẫu", encoding="utf-8")
    (v / "_default.txt").write_text("demo", encoding="utf-8")
    (v / "demo.prompt.pt").write_bytes(b"cache")
    bgm = st / "assets" / "bgm"
    bgm.mkdir(parents=True)
    (bgm / "bgm-library.json").write_text('{"styles":[{"name":"neutral"}]}', encoding="utf-8")
    (bgm / "neutral.mp3").write_bytes(b"ID3")
    (st / "station.json").write_text('{"contract":"1.0.0"}', encoding="utf-8")
    (st / "omnivoice" / ".venv" / "Lib").mkdir(parents=True)
    (st / "omnivoice" / ".venv" / "Lib" / "x.py").write_text("", encoding="utf-8")
    (st / "cache").mkdir()
    (st / "cache" / "c.bin").write_bytes(b"c")
    (st / "out").mkdir()
    (st / "out" / "a.wav").write_bytes(b"o")
    return st


PERSONAL = {"omnivoice/voices/demo.wav", "omnivoice/voices/demo.txt",
            "omnivoice/voices/_default.txt", "assets/bgm/bgm-library.json",
            "assets/bgm/neutral.mp3", "station.json"}


# ── export --personal / import ─────────────────────────────────────────────────────────

def test_export_personal_packs_exactly_the_personal_set(live, tmp_path, capsys):
    z = tmp_path / "p.zip"
    rc = cli.main(["export", "--personal", "--station", str(live), "--out", str(z), "--json"])
    res = last_json(capsys.readouterr()[0])
    assert rc == 0 and res["ok"]
    names = set(zipfile.ZipFile(z).namelist())
    assert names - {station.MANIFEST} == PERSONAL
    manifest = json.loads(zipfile.ZipFile(z).read(station.MANIFEST))
    assert manifest["kind"] == "personal" and set(manifest["files"]) == PERSONAL


def test_export_personal_music_channels_opt_in_and_no_machine_venv(live, tmp_path, capsys):
    """Fable 7: gói mang `music/channels` khi có `--with-music-channels`; KHÔNG mang `venv` tuyệt đối của máy nguồn."""
    (live / "music" / "channels" / "kenh-a").mkdir(parents=True)
    (live / "music" / "channels" / "kenh-a" / "intro.mp3").write_bytes(b"ID3")
    (live / "station.json").write_text(json.dumps(
        {"contract": "1.2.0", "venv": "C:\\May\\Nguon\\venv", "default_profile": "demo"}), encoding="utf-8")
    z0, z1 = tmp_path / "a.zip", tmp_path / "b.zip"
    assert cli.main(["export", "--personal", "--station", str(live), "--out", str(z0), "--json"]) == 0
    assert cli.main(["export", "--personal", "--with-music-channels", "--station", str(live),
                     "--out", str(z1), "--json"]) == 0
    capsys.readouterr()
    assert "music/channels/kenh-a/intro.mp3" not in zipfile.ZipFile(z0).namelist()
    assert "music/channels/kenh-a/intro.mp3" in zipfile.ZipFile(z1).namelist()
    assert json.loads(zipfile.ZipFile(z1).read(station.MANIFEST))["with_music_channels"] is True
    for z in (z0, z1):
        sj = json.loads(zipfile.ZipFile(z).read("station.json"))
        assert "venv" not in sj and sj["default_profile"] == "demo"
    # nguồn không bị sửa
    assert json.loads((live / "station.json").read_text(encoding="utf-8"))["venv"].startswith("C:")
    # import: trạm trống -> không có venv; trạm đích đã có venv -> giữ của nó (kể cả gói cũ có venv lạ)
    new = tmp_path / "new"
    station.import_personal(str(z1), str(new))
    assert "venv" not in json.loads((new / "station.json").read_text(encoding="utf-8"))
    (new / "station.json").write_text(json.dumps({"venv": "/may/dich/venv"}), encoding="utf-8")
    station.import_personal(str(z1), str(new), force=True)
    sj = json.loads((new / "station.json").read_text(encoding="utf-8"))
    assert sj["venv"] == "/may/dich/venv" and sj["default_profile"] == "demo"


@pytest.mark.parametrize("bad", ["omnivoice/voices/x_token.json", "assets/bgm/.env",
                                 "omnivoice/voices/client_secret.json"])
def test_export_refuses_secret_like_files(bad, live, tmp_path, capsys):
    (live / bad).write_text("{}", encoding="utf-8")
    z = tmp_path / "p.zip"
    rc = cli.main(["export", "--personal", "--station", str(live), "--out", str(z)])
    assert rc == 2 and not z.exists()
    assert os.path.basename(bad) in capsys.readouterr()[1]


@pytest.mark.parametrize("name", ["demo.prompt.pt", "DEMO.PROMPT.PT", "Demo.Prompt.Pt",
                                  "omnivoice/voices/a.PYC", "b.pyc"])
def test_skip_file_same_verdict_on_every_os(name):
    """Luật đóng gói không được đổi theo hệ điều hành.

    `fnmatch.fnmatch` gọi `os.path.normcase`: trên Windows nó hạ hoa/thường, trên POSIX
    không. Để nguyên thì `DEMO.PROMPT.PT` bị bỏ qua ở máy này mà lọt vào `export --personal`
    ở máy kia — gói phình lên vì cache dựng lại được, và không ai đoán ra vì sao hai máy
    khác nhau. Test này chạy y hệt trên cả hai OS đích.
    """
    assert station._skip_file(name) is True, name


@pytest.mark.parametrize("name", ["demo.wav", "prompt.pt.txt", "station.json", "a.pycx"])
def test_skip_file_keeps_real_files(name):
    assert station._skip_file(name) is False, name


@pytest.mark.parametrize("name", ["X_TOKEN.json", ".ENV", "Client_Secret.json", "key.PEM"])
def test_is_secret_name_same_verdict_on_every_os(name):
    assert station._is_secret_name(name) is True, name


def test_export_without_personal_is_2(live, tmp_path):
    assert cli.main(["export", "--station", str(live), "--out", str(tmp_path / "p.zip")]) == 2


def test_import_roundtrip_and_conflicts(live, tmp_path):
    z = tmp_path / "p.zip"
    station.export_personal(str(live), str(z))
    new = tmp_path / "new"
    res = station.import_personal(str(z), str(new))
    assert set(res["written"]) == PERSONAL
    assert (new / "omnivoice" / "voices" / "demo.txt").read_text(encoding="utf-8") == "lời mẫu"
    # lần hai: trùng file ⇒ từ chối cả gói, không ghi gì
    (new / "omnivoice" / "voices" / "demo.txt").write_text("sửa tay", encoding="utf-8")
    with pytest.raises(station.ContractError, match="đã có"):
        station.import_personal(str(z), str(new))
    assert (new / "omnivoice" / "voices" / "demo.txt").read_text(encoding="utf-8") == "sửa tay"
    station.import_personal(str(z), str(new), force=True)
    assert (new / "omnivoice" / "voices" / "demo.txt").read_text(encoding="utf-8") == "lời mẫu"


def test_import_rejects_path_traversal(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(station.MANIFEST, json.dumps({"kind": "personal", "files": ["../x.txt"]}))
        zf.writestr("../x.txt", "x")
    with pytest.raises(station.ContractError):
        station.import_personal(str(z), str(tmp_path / "st"))
    assert not (tmp_path / "x.txt").exists()


@pytest.mark.parametrize("member", [
    "foo/C:/x.txt",          # ổ đĩa ở part GIỮA: os.path.join của Windows RESET tại đó ⇒ 'C:\\x.txt'
    "foo/c:nasty.txt",       # ổ đĩa + tên file, không dấu gạch ⇒ 'c:nasty.txt' (thư mục hiện hành ổ C)
    "C:/x.txt",              # ổ đĩa ngay part đầu
    "C:x.txt",
    "../x.txt",              # thoát lên trên
    "foo/../../x.txt",
    "/etc/x.txt",            # đường tuyệt đối POSIX
    "\\\\?\\C:\\x.txt",      # tiền tố đường dài Windows
    "\\\\server\\share\\x.txt",   # UNC
    "",
    "foo//x.txt",
])
def test_safe_member_rejects_every_escape(member):
    assert station._safe_member(member) is False, member


@pytest.mark.parametrize("member", ["a.txt", "omnivoice/voices/demo.wav", "a/b/c.txt"])
def test_safe_member_accepts_plain_relative(member):
    assert station._safe_member(member) is True, member


@contextlib.contextmanager
def path_flavour(mod):
    """Ép `os.path` sang một họ đường dẫn (`posixpath` / `ntpath`) trong một đoạn HẸP.

    `station` gọi `os.path.*`, nên đổi thuộc tính `os.path` là đổi ở cấp TIẾN TRÌNH — mọi
    thư viện khác trong lúc đó cũng thấy. Vì vậy: chỉ bọc đúng lời gọi cần đo, gom kết quả
    ra biến, và **assert bên ngoài** — nếu assert đỏ thì traceback của pytest vẫn chạy trên
    `os.path` thật.
    """
    old = os.path
    os.path = mod
    try:
        yield
    finally:
        os.path = old


# Trạm giả cho từng họ: phải TUYỆT ĐỐI **theo chính họ đó**. Đưa đường Windows vào
# `posixpath` thì `realpath` không còn bất biến (mỗi lần gọi lại ghép thêm cwd vào đầu) và
# test sẽ đỏ vì đồ nghề, không phải vì cổng.
PATH_FLAVOURS = [
    pytest.param(posixpath, "/srv/voice-station/st", id="posix"),
    pytest.param(ntpath, "C:\\srv\\voice-station\\st", id="windows"),
]


@pytest.mark.parametrize("flavour, st", PATH_FLAVOURS)
def test_member_target_is_a_second_gate(monkeypatch, flavour, st):
    """Lớp hai (commonpath) phải tự đứng vững: cho `_safe_member` nói dối rồi kiểm lại.

    Chạy HAI LƯỢT, mỗi họ đường dẫn một lượt, nên khẳng định không còn phụ thuộc OS đang
    chạy test. Cạm bẫy đã trả giá: `"D:/x.txt"` là đường TUYỆT ĐỐI trên Windows nhưng chỉ là
    một TÊN THƯ MỤC hợp lệ trên POSIX — viết assert theo một họ thì xanh ở đây, đỏ ở kia.

    Hợp đồng thật của lớp hai, phát biểu một lần cho mọi họ: **trả None khi và chỉ khi đích
    rơi ra ngoài trạm.** Nên `D:/x.txt` bị chặn ở họ Windows (khác ổ) mà được nhận ở họ
    POSIX (thư mục tên `D:` NẰM TRONG trạm — không có gì để chặn; lớp một vẫn từ chối nó vì
    có dấu hai chấm, xem test riêng ở trên).

    Phạm vi lớp hai KHÔNG bao: `foo/C:/x.txt` khi trạm cũng nằm trên ổ C, vì `os.path.join`
    nuốt luôn `C:` cùng ổ — ca đó là việc của lớp một.
    """
    monkeypatch.setattr(station, "_safe_member", lambda n: True)
    names = ("../x.txt", "foo/../../../x.txt", "D:/x.txt", "omnivoice/voices/demo.wav")
    with path_flavour(flavour):
        root = flavour.realpath(st)
        got = {n: station._member_target(st, n) for n in names}

    assert got["../x.txt"] is None, "thoát lên trên phải bị chặn ở mọi họ đường dẫn"
    assert got["foo/../../../x.txt"] is None, "thoát nhiều cấp phải bị chặn ở mọi họ"
    if flavour is ntpath:
        assert got["D:/x.txt"] is None, "ổ đĩa khác = ngoài trạm ⇒ họ Windows phải chặn"
    else:
        assert got["D:/x.txt"] is not None and \
            got["D:/x.txt"].startswith(root + flavour.sep), \
            "trên POSIX `D:` chỉ là tên thư mục trong trạm — chặn ở đây là chặn nhầm"
    good = got["omnivoice/voices/demo.wav"]
    assert good is not None and good.endswith(flavour.join("voices", "demo.wav"))


def test_import_rejects_windows_drive_member(tmp_path, monkeypatch):
    """`voice-studio import` một gói 'giọng của bạn tôi' không được ghi ra ngoài trạm.

    `chdir` vào tmp_path có chủ đích: khi cổng hỏng, `os.path.join` trả đường **theo ổ đĩa**
    (`C:x.txt`) — tức ghi vào thư mục hiện hành của ổ C. Đứng ở tmp_path thì vết đổ đúng vào
    `tmp_path/x.txt`, vừa chứng minh được rò, vừa không rải rác ra repo.
    """
    monkeypatch.chdir(tmp_path)
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(station.MANIFEST, json.dumps({"kind": "personal", "files": ["foo/C:/x.txt"]}))
        zf.writestr("foo/C:/x.txt", "x")
    with pytest.raises(station.ContractError, match="nguy hiểm"):
        station.import_personal(str(z), str(tmp_path / "st"))
    assert not (tmp_path / "x.txt").exists(), "RÒ: gói ghi được ra ngoài trạm"


def test_import_rejects_zip_without_manifest(tmp_path):
    z = tmp_path / "plain.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.txt", "a")
    with pytest.raises(station.ContractError, match="không phải gói"):
        station.import_personal(str(z), str(tmp_path / "st"))


# ── backup / migrate ───────────────────────────────────────────────────────────────────

@pytest.fixture
def embedded_repo(tmp_path, monkeypatch, live):
    r = tmp_path / "repo"
    (r / "voice_studio").mkdir(parents=True)
    (r / "pyproject.toml").write_text("", encoding="utf-8")
    shutil.move(str(live), str(r / "workspaces"))
    (r / ".env").write_text("HF_TOKEN=gia\n", encoding="utf-8")
    (r / "studio.local.json").write_text(json.dumps(
        {"mode": "embedded", "station_path": "workspaces", "secrets": ".env"}), encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(r))
    return r


def test_backup_zips_workspace_without_env_by_default(embedded_repo, tmp_path):
    z = tmp_path / "b.zip"
    station.backup(str(z))
    names = set(zipfile.ZipFile(z).namelist())
    assert "omnivoice/voices/demo.wav" in names and "station.json" in names
    assert not any(n.startswith(("omnivoice/.venv/", "cache/", "out/")) for n in names)
    assert not any(n.endswith(".prompt.pt") for n in names)
    assert ".env" not in names
    z2 = tmp_path / "b2.zip"
    station.backup(str(z2), with_env=True)
    assert ".env" in zipfile.ZipFile(z2).namelist()


@pytest.mark.parametrize("env_present", [False, True], ids=["without-env", "with-env"])
@pytest.mark.parametrize("empty_target", [False, True], ids=["absent-target", "empty-target"])
def test_migrate_to_separate_moves_workspace_and_env(
        embedded_repo, tmp_path, env_present, empty_target):
    source = embedded_repo / "workspaces"
    marker = {"contract": "1.0.0", "mode": "embedded", "custom": {"keep": True}}
    (source / "station.json").write_text(json.dumps(marker), encoding="utf-8")
    (source / "nested" / "empty").mkdir(parents=True)
    (source / "nested" / "dữ-liệu.bin").write_bytes(bytes(range(256)))
    before = _hashes(source)
    before_dirs = sorted(p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_dir())
    source_env = embedded_repo / ".env"
    if not env_present:
        source_env.unlink()
    env_digest = hashlib.sha256(source_env.read_bytes()).hexdigest() if env_present else None
    local_path = embedded_repo / "studio.local.json"
    local_before = json.loads(local_path.read_text(encoding="utf-8"))
    local_before["custom"] = {"keep": True}
    local_path.write_text(json.dumps(local_before), encoding="utf-8")
    target = tmp_path / "home" / "dich"
    if empty_target:
        target.mkdir(parents=True)

    res = station.migrate_to_separate(str(target))

    after = _hashes(target)
    assert set(after) == set(before)
    assert {k: v for k, v in after.items() if k != "station.json"} == {
        k: v for k, v in before.items() if k != "station.json"}
    assert sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_dir()) == before_dirs
    assert json.loads((target / "station.json").read_text(encoding="utf-8")) == {
        **marker, "mode": "separate"}
    assert not source.exists()
    assert not source_env.exists()
    moved_env = tmp_path / "home" / ".secret" / "voice-studio" / ".env"
    assert moved_env.exists() is env_present
    if env_present:
        assert hashlib.sha256(moved_env.read_bytes()).hexdigest() == env_digest
    local = json.loads(local_path.read_text(encoding="utf-8"))
    assert local == {**local_before, "mode": "separate", "station": str(target), "station_path": str(target),
                     "secrets": station.SECRET_STORE}
    assert res["mode"] == "separate"
    assert os.path.normcase(res["station"]) == os.path.normcase(str(target))
    assert res["env_moved_to"] == (str(moved_env) if env_present else None)
    assert os.path.normcase(_env.station_dir()) == os.path.normcase(str(target))


def test_migrate_checks_env_conflict_before_moving_anything(embedded_repo, tmp_path):
    existing = tmp_path / "home" / ".secret" / "voice-studio" / ".env"
    existing.parent.mkdir(parents=True)
    existing.write_text("CU=1\n", encoding="utf-8")
    with pytest.raises(station.ContractError, match="gộp tay"):
        station.migrate_to_separate(str(tmp_path / "home" / "dich"))
    assert (embedded_repo / "workspaces" / "station.json").is_file()
    assert (embedded_repo / ".env").is_file() and not (tmp_path / "home" / "dich").exists()


def test_migrate_refuses_non_empty_target(embedded_repo, tmp_path):
    target = tmp_path / "busy"
    target.mkdir()
    (target / "x").write_text("x", encoding="utf-8")
    with pytest.raises(station.ContractError):
        station.migrate_to_separate(str(target))
    assert (embedded_repo / "workspaces" / "station.json").is_file()


# ── migrate: hỏi rõ nơi dời; không bao giờ đoán một thư mục ẩn dưới home ──────────────────

def _tree_snapshot(*roots):
    out = {}
    for root in roots:
        for dp, dn, fn in os.walk(root):
            for n in dn:
                out[os.path.join(dp, n)] = None
            for n in fn:
                p = os.path.join(dp, n)
                out[p] = Path(p).read_bytes()
    return out


def _opcos_var(tmp_path, monkeypatch, value=None):
    ws = tmp_path / "opcos-ws"
    ws.mkdir(exist_ok=True)
    monkeypatch.setenv("OPCOS_WORKSPACES", value if value is not None else str(ws))
    return ws


def test_migrate_accepts_the_old_singular_workspace_as_source(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / "voice_studio").mkdir(parents=True)
    (r / "pyproject.toml").write_text("", encoding="utf-8")
    old = r / "workspace"
    (old / "omnivoice" / "voices").mkdir(parents=True)
    (old / "station.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(r))
    dest = tmp_path / "ngoai"
    res = station.migrate_to_separate(str(dest))
    assert os.path.normcase(res["station"]) == os.path.normcase(str(dest))
    assert (dest / "station.json").is_file() and not old.exists()


def test_migrate_without_a_target_has_no_default(embedded_repo, tmp_path):
    with pytest.raises(station.ContractError, match="--station"):
        station.migrate_to_separate(None)
    assert (embedded_repo / "workspaces" / "station.json").is_file()
    assert not (tmp_path / "home" / "dich").exists()


@pytest.mark.parametrize("argv", [["migrate", "--to", "separate", "--non-interactive", "--json"],
                                  ["migrate", "--to", "separate", "--json"]])
def test_migrate_non_interactive_requires_station_code_2(argv, embedded_repo, tmp_path, capsys):
    before = _tree_snapshot(embedded_repo, tmp_path / "home")
    rc = cli.main(argv)
    out, err = capsys.readouterr()
    assert rc == 2 and last_json(out)["ok"] is False
    assert "--station" in err
    assert _tree_snapshot(embedded_repo, tmp_path / "home") == before


def test_migrate_cli_with_station_moves_without_asking(embedded_repo, tmp_path, capsys):
    dest = tmp_path / "chon" / "tram"
    rc = cli.main(["migrate", "--to", "separate", "--station", str(dest),
                   "--non-interactive", "--json"])
    out, _ = capsys.readouterr()
    assert rc == 0 and last_json(out)["station"] == str(dest)
    assert (dest / "omnivoice" / "voices" / "demo.wav").is_file()


def test_migrate_asks_where_and_confirms_with_counts(embedded_repo, tmp_path, monkeypatch):
    ws = _opcos_var(tmp_path, monkeypatch)
    files = [os.path.join(dp, n) for dp, _d, fn in os.walk(embedded_repo / "workspaces") for n in fn]
    files.append(str(embedded_repo / ".env"))                   # .env đi theo trạm
    n_files, size = len(files), sum(os.path.getsize(f) for f in files)
    prompts = []
    answers = iter(["", "y"])                                   # Enter = nơi gợi ý, rồi xác nhận
    res = station.do_migrate(ask=lambda p: prompts.append(p) or next(answers))
    want = os.path.abspath(str(ws / STATION_REL))
    assert os.path.normcase(res["station"]) == os.path.normcase(want)
    assert (ws / STATION_REL / "omnivoice" / "voices" / "demo.wav").is_file()
    assert not (embedded_repo / "workspaces").exists()
    ask_where, confirm = prompts
    assert want in ask_where                                    # gợi ý hiện đường tuyệt đối
    assert want in confirm and "y/N" in confirm
    assert f"{n_files} file" in confirm and f"{size} byte" in confirm


@pytest.mark.parametrize("answer", ["", "n", "no", "khong", "x"])
def test_migrate_declined_moves_nothing(answer, embedded_repo, tmp_path, monkeypatch):
    _opcos_var(tmp_path, monkeypatch)
    before = _tree_snapshot(embedded_repo, tmp_path / "opcos-ws", tmp_path / "home")
    answers = iter(["", answer])
    with pytest.raises(station.ContractError, match="huỷ"):
        station.do_migrate(ask=lambda p: next(answers))
    assert _tree_snapshot(embedded_repo, tmp_path / "opcos-ws", tmp_path / "home") == before


def test_migrate_without_opcos_var_has_no_suggestion_and_enter_cancels(embedded_repo, tmp_path):
    prompts = []
    with pytest.raises(station.ContractError, match="huỷ"):
        station.do_migrate(ask=lambda p: prompts.append(p) or "")
    assert len(prompts) == 1 and "Gợi ý" not in prompts[0]
    assert (embedded_repo / "workspaces" / "station.json").is_file()


def test_migrate_typed_path_is_made_absolute_and_confirmed(embedded_repo, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    answers = iter(["dich-tuong-doi", "Y"])
    res = station.do_migrate(ask=lambda p: next(answers))
    want = os.path.abspath(str(tmp_path / "dich-tuong-doi"))
    assert os.path.normcase(res["station"]) == os.path.normcase(want)
    assert (tmp_path / "dich-tuong-doi" / "station.json").is_file()


def test_migrate_relative_opcos_var_is_suggested_as_absolute(embedded_repo, tmp_path, monkeypatch):
    (tmp_path / "rel").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPCOS_WORKSPACES", "rel")
    prompts = []
    answers = iter(["", "y"])
    res = station.do_migrate(ask=lambda p: prompts.append(p) or next(answers))
    want = os.path.abspath(str(tmp_path / "rel" / STATION_REL))
    assert os.path.isabs(res["station"]) and os.path.normcase(res["station"]) == os.path.normcase(want)
    assert want in prompts[0]
    local = json.loads((embedded_repo / "studio.local.json").read_text(encoding="utf-8"))
    assert os.path.isabs(local["station_path"])


def test_migrate_rejects_busy_target_before_confirming(embedded_repo, tmp_path, monkeypatch):
    ws = _opcos_var(tmp_path, monkeypatch)
    (ws / STATION_REL).mkdir(parents=True)
    (ws / STATION_REL / "x").write_text("x", encoding="utf-8")
    prompts = []
    with pytest.raises(station.ContractError, match="không rỗng"):
        station.do_migrate(ask=lambda p: prompts.append(p) or "")
    assert len(prompts) == 1                                    # chưa tới câu xác nhận
    assert (embedded_repo / "workspaces" / "station.json").is_file()


@pytest.mark.parametrize("sub", ["sub/x", "sub", ""])
def test_migrate_target_inside_the_source_is_refused_cleanly(sub, embedded_repo):
    ws = embedded_repo / "workspaces"
    target = ws / sub if sub else ws
    before = _tree_snapshot(embedded_repo)
    with pytest.raises(station.ContractError, match="nằm trong"):
        station.migrate_to_separate(str(target))
    assert _tree_snapshot(embedded_repo) == before                # không để lại thư mục rỗng nào


def test_migrate_typed_target_inside_the_source_is_refused_before_confirming(embedded_repo):
    prompts = []
    inside = embedded_repo / "workspaces" / "sub" / "x"
    with pytest.raises(station.ContractError, match="nằm trong"):
        station.do_migrate(ask=lambda p: prompts.append(p) or str(inside))
    assert len(prompts) == 1 and not (embedded_repo / "workspaces" / "sub").exists()


def test_migrate_typed_path_with_quotes_is_unwrapped(embedded_repo, tmp_path):
    dest = tmp_path / "dan-vao"
    answers = iter([f'"{dest}"', "y"])
    res = station.do_migrate(ask=lambda p: next(answers))
    assert os.path.normcase(res["station"]) == os.path.normcase(str(dest))
    assert (dest / "station.json").is_file()


def test_migrate_station_flag_with_quotes_is_unwrapped(embedded_repo, tmp_path, capsys):
    dest = tmp_path / "co-ngoac"
    rc = cli.main(["migrate", "--to", "separate", "--station", f'"{dest}"', "--json"])
    out, _ = capsys.readouterr()
    assert rc == 0 and os.path.normcase(last_json(out)["station"]) == os.path.normcase(str(dest))


@pytest.mark.parametrize("n, text", [(0, "0 byte"), (1023, "1023 byte"), (1536, "1.5 KB"),
                                     (5 * 1024 * 1024, "5.0 MB"), (3 * 1024 ** 3, "3.0 GB")])
def test_migrate_sizes_are_human_readable(n, text):
    assert station._human_size(n) == text


def test_migrate_confirm_shows_human_size(embedded_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(station, "_tree_stats", lambda ws, env_file: (7, 2 * 1024 * 1024))
    prompts = []
    answers = iter([str(tmp_path / "d"), "n"])
    with pytest.raises(station.ContractError):
        station.do_migrate(ask=lambda p: prompts.append(p) or next(answers))
    assert "7 file" in prompts[1] and "2.0 MB" in prompts[1] and "byte" not in prompts[1]


def test_migrate_does_not_walk_the_tree_when_station_is_given(embedded_repo, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("không cần đếm file khi đã có --station")
    monkeypatch.setattr(station, "_tree_stats", boom)
    res = station.migrate_to_separate(str(tmp_path / "d"))
    assert (tmp_path / "d" / "station.json").is_file() and res["mode"] == "separate"


def test_migrate_failure_leaves_the_users_empty_target_directory_in_place(embedded_repo, tmp_path, monkeypatch):
    """Đích là thư mục RỖNG có sẵn của người dùng; dời hỏng ("chưa đụng gì") thì nó phải còn nguyên."""
    dest = tmp_path / "dich-rong"
    dest.mkdir()

    def fail(src, dst):
        raise station.ContractError("không dời được (giả)")
    monkeypatch.setattr(station, "_move_tree", fail)
    with pytest.raises(station.ContractError, match="giả"):
        station.migrate_to_separate(str(dest))
    assert dest.is_dir() and not os.listdir(dest)
    assert (embedded_repo / "workspaces" / "station.json").is_file()


def test_migrate_station_pointing_at_a_file_is_code_2(embedded_repo, tmp_path, capsys):
    f = tmp_path / "la-mot-file"
    f.write_text("x", encoding="utf-8")
    rc = cli.main(["migrate", "--to", "separate", "--station", str(f), "--json"])
    out, err = capsys.readouterr()
    assert rc == 2 and last_json(out)["ok"] is False and "thư mục" in err
    assert "Traceback" not in err and f.read_text(encoding="utf-8") == "x"
    assert (embedded_repo / "workspaces" / "station.json").is_file()


def test_migrate_typed_file_answer_is_a_contract_error(embedded_repo, tmp_path):
    f = tmp_path / "la-mot-file"
    f.write_text("x", encoding="utf-8")
    prompts = []
    with pytest.raises(station.ContractError, match="thư mục"):
        station.do_migrate(ask=lambda p: prompts.append(p) or str(f))
    assert len(prompts) == 1                                     # chưa tới câu xác nhận


@pytest.mark.parametrize("exc", [OSError("đĩa đầy (giả)"), shutil.Error("chép hỏng (giả)"),
                                 station.ContractError("không dời được (giả)")])
def test_migrate_any_move_failure_restores_the_empty_target_and_reraises(exc, embedded_repo, tmp_path,
                                                                         monkeypatch):
    dest = tmp_path / "dich-rong"
    dest.mkdir()

    def fail(src, dst):
        raise exc
    monkeypatch.setattr(station, "_move_tree", fail)
    with pytest.raises(type(exc)) as got:
        station.migrate_to_separate(str(dest))
    assert got.value is exc                                      # lỗi gốc không bị nuốt
    assert dest.is_dir() and not os.listdir(dest)


def test_migrate_eof_is_a_contract_error(embedded_repo, tmp_path, monkeypatch):
    _opcos_var(tmp_path, monkeypatch)

    def eof(_p):
        raise EOFError
    with pytest.raises(station.ContractError, match="--station"):
        station.do_migrate(ask=eof)
    assert (embedded_repo / "workspaces" / "station.json").is_file()


# ── update = git pull --ff-only, không bao giờ xoá ────────────────────────────────────────

@pytest.mark.skipif(not HAS_GIT, reason="cần git")
def test_update_fast_forwards_and_keeps_workspace(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", str(origin))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", str(origin), str(seed))
    (seed / "a.txt").write_text("1", encoding="utf-8")
    git(seed, "add", "a.txt")
    git(seed, "commit", "-m", "1")
    git(seed, "push", "origin", "HEAD:main")
    user = tmp_path / "user"
    git(tmp_path, "clone", str(origin), str(user))
    (user / "workspace").mkdir()
    (user / "workspace" / "mine.txt").write_text("của tôi", encoding="utf-8")
    (seed / "a.txt").write_text("2", encoding="utf-8")
    git(seed, "commit", "-am", "2")
    git(seed, "push", "origin", "HEAD:main")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(user))
    res = station.update()
    assert os.path.normcase(res["repo"]) == os.path.normcase(str(user))
    assert (user / "a.txt").read_text(encoding="utf-8") == "2"
    assert (user / "workspace" / "mine.txt").read_text(encoding="utf-8") == "của tôi"
    # Mã đang chạy KHÔNG nằm trong bản clone vừa pull ⇒ như bản sao của máy chạy lịch: pull chưa
    # đổi gì trong venv, phải in lệnh cài lại (docs/INSTALL.md mục 3).
    assert res["reinstall"] and f"{user}[engine]" in res["reinstall"]


def test_installed_copy_tells_editable_from_copy(tmp_path):
    pkg_repo = Path(station.__file__).resolve().parent.parent
    assert station.installed_copy(str(pkg_repo)) is False      # chạy từ chính bản clone (-e)
    assert station.installed_copy(str(tmp_path)) is True       # bản clone ở chỗ khác


def test_update_without_repo_is_2(monkeypatch):
    monkeypatch.setattr(_env, "repo_root", lambda: None)
    with pytest.raises(station.ContractError):
        station.update()


# ── doctor phần F17 ───────────────────────────────────────────────────────────────────

def by_name(checks):
    return {c["name"]: c for c in checks}


def test_doctor_red_on_two_sources(embedded_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("WS_AGENT_VOICE_STUDIO", str(tmp_path / "ngoai"))
    c = by_name(doctor.run_checks())
    assert c["two-sources"]["level"] == "error"


def test_doctor_no_two_sources_when_only_workspace(embedded_repo):
    c = by_name(doctor.run_checks())
    assert "two-sources" not in c or c["two-sources"]["ok"]
    assert c["station-json"]["ok"]


def test_doctor_warns_missing_station_json(tmp_path, monkeypatch):
    st = tmp_path / "st"
    (st / "omnivoice" / "voices").mkdir(parents=True)
    monkeypatch.setenv("VOICE_STATION", str(st))
    c = by_name(doctor.run_checks())
    assert c["station-json"]["level"] == "warn" and "init" in c["station-json"]["hint"]


def test_doctor_red_on_broken_station_json(tmp_path, monkeypatch):
    st = tmp_path / "st"
    st.mkdir()
    (st / "station.json").write_text("{hỏng", encoding="utf-8")
    monkeypatch.setenv("VOICE_STATION", str(st))
    assert by_name(doctor.run_checks())["station-json"]["level"] == "error"


@pytest.mark.skipif(not HAS_GIT, reason="cần git")
def test_doctor_red_when_workspace_is_tracked(embedded_repo):
    git(embedded_repo, "init")
    git(embedded_repo, "add", "-f", "workspaces/station.json")
    c = by_name(doctor.run_checks())
    assert c["git-tracked"]["level"] == "error"


def test_doctor_warns_cloud_synced_repo(tmp_path, monkeypatch):
    r = tmp_path / "OneDrive - X" / "repo"
    (r / "workspaces").mkdir(parents=True)
    (r / ".git").write_text("gitdir: fixture\n", encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(r))
    assert by_name(doctor.run_checks())["cloud-sync"]["level"] == "warn"


# ── hook pre-commit ───────────────────────────────────────────────────────────────────

@pytest.fixture
def gitrepo(tmp_path):
    if not HAS_GIT:
        pytest.skip("cần git")
    r = tmp_path / "g"
    r.mkdir()
    git(r, "init")
    return r


def stage(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    git(repo, "add", "-f", rel)


@pytest.mark.parametrize("rel,text,blocked", [
    ("workspaces/omnivoice/voices/a.txt", "x", True),
    ("workspace/omnivoice/voices/a.txt", "x", True),          # tên cũ (số ít) vẫn bị chặn
    (".env", "A=1", True),
    ("studio.local.json", "{}", True),
    (".env.example", "HF_TOKEN=", False),
    ("docs/a.md", "không có gì", False),
    ("cfg.py", "key = 'hf_" + "A" * 30 + "'", True),
    ("cfg2.py", "T = 'ghp_" + "b" * 36 + "'", True),
])
def test_precommit_blocks(gitrepo, rel, text, blocked):
    stage(gitrepo, rel, text)
    problems = precommit.check(str(gitrepo))
    assert bool(problems) is blocked, problems


# ── uninstall: gỡ phần mềm, giữ dữ liệu ───────────────────────────────────────────────

def tree_hash(root):
    out = {}
    for dp, _dn, fn in os.walk(root):
        for n in fn:
            full = os.path.join(dp, n)
            out[os.path.relpath(full, root)] = station._sha256(full)
    return out


@pytest.fixture
def pip_calls(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "Successfully uninstalled", "")
    monkeypatch.setattr(station.subprocess, "run", fake_run)
    return calls


def put_hook(repo, text):
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-commit").write_text(text, encoding="utf-8")
    return hooks / "pre-commit"


def test_uninstall_dry_run_touches_nothing(embedded_repo, pip_calls, capsys):
    hook = put_hook(embedded_repo, station._hook_text())
    rc = cli.main(["uninstall", "--dry-run", "--json"])
    res = last_json(capsys.readouterr().out)
    assert rc == 0 and res["dry_run"] is True and res["removed"] == []
    assert hook.is_file() and pip_calls == []
    assert os.path.samefile(res["remove_hook"], hook)


def test_uninstall_yes_removes_hook_and_package_keeps_station(embedded_repo, pip_calls, capsys):
    import sys
    hook = put_hook(embedded_repo, station._hook_text())
    before = tree_hash(embedded_repo / "workspaces")
    rc = cli.main(["uninstall", "--yes", "--json"])
    res = last_json(capsys.readouterr().out)
    assert rc == 0 and not hook.exists()
    assert pip_calls == [[sys.executable, "-m", "pip", "uninstall", "-y", "agent-voice-studio"]]
    assert tree_hash(embedded_repo / "workspaces") == before          # giọng không suy suyển
    assert (embedded_repo / ".env").is_file() and (embedded_repo / "studio.local.json").is_file()
    assert any("workspace" in k for k in res["kept"])
    assert any("claude plugin uninstall" in c for c in res["host_commands"])


def test_uninstall_keeps_a_foreign_hook(embedded_repo, pip_calls, capsys):
    hook = put_hook(embedded_repo, "#!/bin/sh\nexec lint-staged\n")
    rc = cli.main(["uninstall", "--yes", "--keep-package", "--json"])
    res = last_json(capsys.readouterr().out)
    assert rc == 0 and hook.is_file() and res["remove_hook"] is None
    assert pip_calls == []                                            # --keep-package


def test_uninstall_without_yes_and_nobody_to_ask_is_2(embedded_repo, pip_calls, capsys):
    hook = put_hook(embedded_repo, station._hook_text())
    rc = cli.main(["uninstall", "--json"])
    out, err = capsys.readouterr()
    assert rc == 2 and last_json(out)["code"] == 2
    assert hook.is_file() and pip_calls == [] and "--yes" in err


def test_uninstall_pip_failure_is_1_and_names_the_command(embedded_repo, monkeypatch, capsys):
    monkeypatch.setattr(station.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "denied"))
    rc = cli.main(["uninstall", "--yes", "--json"])
    res = last_json(capsys.readouterr().out)
    assert rc == 1 and "pip uninstall" in res["error"]
    assert (embedded_repo / "workspaces" / "station.json").is_file()


# ── doctor: bốn trạng thái ─────────────────────────────────────────────────────────────

def test_doctor_reports_not_checked_honestly(monkeypatch, capsys):
    import sys
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(sys.modules, "omnivoice", None)
    rc = cli.main(["doctor", "--json"])
    out, err = capsys.readouterr()
    res = last_json(out)
    assert rc == 3
    assert {"voices", "weights", "synthesis"} <= set(res["not_checked"])
    nc = by_name(res["checks"])
    assert nc["weights"]["ok"] is None and nc["weights"]["level"] == "not_checked"
    assert "voices" not in res["errors"]                    # chưa kiểm ≠ hỏng
    assert "[NOT_CHECKED]" in err and "[FAIL]" in err


def test_doctor_json_keeps_old_level_names(tmp_path, monkeypatch, capsys):
    st = tmp_path / "st"
    (st / "omnivoice" / "voices").mkdir(parents=True)
    monkeypatch.setenv("VOICE_STATION", str(st))
    res = doctor.run_checks()
    levels = {c["level"] for c in res}
    assert levels <= {"ok", "warn", "error", "not_checked"}
    assert by_name(res)["station"]["ok"] is True and by_name(res)["synthesis"]["level"] == "not_checked"


# Venv không có tệp khai sinh (torch cài không ghim): ngân sách 186/197 — thư mục 248, tệp 260 ⇒ gốc dài hơn
# 62 ký tự là WARN (ca 87 ký tự = ca gãy WinError 206 đã đo). Có tệp khai sinh: 109/150, xem test_runtime_resource_voice.
@pytest.mark.parametrize("venv,level", [
    ("C:\\st\\omnivoice\\.venv", "ok"),
    ("C:\\Users\\someone\\AppData\\Local\\Temp\\vs-t22\\agent-voice-studio\\workspace\\omnivoice\\.venv",
     "warn"),
])
def test_doctor_warns_long_engine_venv_path_on_windows(venv, level):
    c = doctor.win_path_check(venv, windows=True)
    assert c["name"] == "win-path" and c["level"] == level
    if level == "warn":
        assert "WinError 206" in c["hint"]


def test_win_path_check_is_silent_elsewhere():
    assert doctor.win_path_check("/" + "x" * 300, windows=False) is None


# ── doctor: trạm OpcOS + bỏ tầng home ─────────────────────────────────────────

@pytest.fixture
def bare_repo(tmp_path, monkeypatch, sandbox_home):
    r = tmp_path / "bare-repo"
    (r / "voice_studio").mkdir(parents=True)
    (r / "pyproject.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(r))
    return r


def opcos_ws(tmp_path, monkeypatch, marked=True):
    ws = tmp_path / "opcos-ws"
    (ws / STATION_REL).mkdir(parents=True)
    if marked:
        (ws / STATION_REL / "station.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OPCOS_WORKSPACES", str(ws))
    return ws


@pytest.mark.parametrize("target_state", ["missing", "empty", "marked"])
def test_init_rejects_marked_opcos_base_before_accepting_a_target(
        target_state, bare_repo, tmp_path, monkeypatch, capsys):
    """A marked OPCOS_WORKSPACES base is invalid regardless of the target's state."""
    base = tmp_path / "marked-opcos-base"
    base.mkdir()
    (base / "station.json").write_text("{}", encoding="utf-8")
    target = base / STATION_REL
    if target_state != "missing":
        target.mkdir(parents=True)
    if target_state == "marked":
        (target / "station.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OPCOS_WORKSPACES", str(base))
    before_repo = _hashes(bare_repo)
    before_base = _hashes(base)

    rc = cli.main(["init", "--yes", "--json"])

    out, _err = capsys.readouterr()
    error = last_json(out).get("error", "")
    assert rc == 2 and "OPCOS_WORKSPACES" in error and "chính một trạm" in error
    assert _hashes(bare_repo) == before_repo
    assert _hashes(base) == before_base
    assert target.exists() is (target_state != "missing")


def test_init_rejects_marked_opcos_base_through_junction(
        bare_repo, tmp_path, monkeypatch, capsys):
    base = tmp_path / "marked-opcos-base"
    base.mkdir()
    (base / "station.json").write_text("{}", encoding="utf-8")
    (base / STATION_REL).mkdir(parents=True)
    (base / STATION_REL / "station.json").write_text("{}", encoding="utf-8")
    alias = tmp_path / "opcos-alias"
    _junction(alias, base)
    if not (alias / "station.json").is_file() or not (alias / STATION_REL / "station.json").is_file():
        pytest.skip("junction traversal is unavailable here")
    monkeypatch.setenv("OPCOS_WORKSPACES", str(alias))
    assert _env.has_marker(str(alias))
    assert _env.opcos_station() == str(alias / STATION_REL)
    before_repo = _hashes(bare_repo)
    before_base = _hashes(base)

    rc = cli.main(["init", "--yes", "--json"])

    out, _err = capsys.readouterr()
    error = last_json(out).get("error", "")
    assert rc == 2 and "OPCOS_WORKSPACES" in error and "chính một trạm" in error
    assert _hashes(bare_repo) == before_repo
    assert _hashes(base) == before_base


def test_init_uses_marked_voice_child_when_opcos_base_is_ordinary(
        bare_repo, tmp_path, monkeypatch, capsys):
    base = opcos_ws(tmp_path, monkeypatch, marked=True)
    target = base / STATION_REL
    keep = target / "keep.txt"
    keep.write_text("existing target data", encoding="utf-8")
    before_keep = keep.read_bytes()

    rc = cli.main(["init", "--yes", "--json"])

    out, _err = capsys.readouterr()
    result = last_json(out)
    assert rc == 0 and result["ok"]
    assert result["mode"] == "separate"
    assert os.path.normcase(result["station"]) == os.path.normcase(str(target))
    assert keep.read_bytes() == before_keep


def test_init_explicit_station_does_not_validate_unused_marked_opcos_base(
        bare_repo, tmp_path, monkeypatch, capsys):
    base = tmp_path / "marked-opcos-base"
    base.mkdir()
    (base / "station.json").write_text("{}", encoding="utf-8")
    (base / STATION_REL).mkdir(parents=True)
    (base / STATION_REL / "station.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OPCOS_WORKSPACES", str(base))
    explicit = tmp_path / "explicit-station"

    rc = cli.main(["init", "--station", str(explicit), "--json"])

    out, _err = capsys.readouterr()
    result = last_json(out)
    assert rc == 0 and result["ok"]
    assert os.path.normcase(result["station"]) == os.path.normcase(str(explicit))


def test_doctor_reports_opcos_station_in_use(bare_repo, tmp_path, monkeypatch):
    ws = opcos_ws(tmp_path, monkeypatch)
    c = by_name(doctor.run_checks())["opcos-station"]
    assert c["level"] == "ok" and c["ok"]
    assert c["detail"] == str(ws / STATION_REL)


@pytest.mark.parametrize("marked", [True, False])
def test_doctor_silent_when_embedded_was_chosen_on_purpose(marked, bare_repo, tmp_path, monkeypatch):
    """Đã ghi lựa chọn embedded vào studio.local.json thì có `đích OpcOS` cũng không nhắc mỗi lần."""
    opcos_ws(tmp_path, monkeypatch, marked=marked)
    (bare_repo / "studio.local.json").write_text(
        json.dumps({"mode": "embedded", "station_path": "workspaces"}), encoding="utf-8")
    assert "opcos-station" not in by_name(doctor.run_checks())


def test_doctor_still_hints_when_nothing_was_chosen(bare_repo, tmp_path, monkeypatch):
    opcos_ws(tmp_path, monkeypatch)
    (bare_repo / "studio.local.json").write_text(json.dumps({"mode": "separate"}), encoding="utf-8")
    assert "opcos-station" in by_name(doctor.run_checks())


OLD_DATA = "Có dữ liệu cũ ở nơi khác? Dùng `--station <đường>`"


def test_old_data_sentence_is_in_doctor(bare_repo):
    c = doctor.run_checks()
    assert any(OLD_DATA in (x["detail"] + x["hint"]) for x in c)
    assert "." + "voice" not in json.dumps(c, ensure_ascii=False)       # không nêu tên thư mục ẩn nào


def test_old_data_sentence_is_in_the_code_3_messages(tmp_path, monkeypatch, capsys):
    # trạm chưa xác định (bản cài không có repo)
    rc = cli.main(["export", "--personal", "--out", str(tmp_path / "x.zip"), "--json"])
    out = capsys.readouterr().out
    assert rc == 3 and OLD_DATA in last_json(out)["error"]
    # trạm đã trỏ nhưng thư mục chưa có
    with pytest.raises(station.StationMissing, match="Có dữ liệu cũ"):
        station.export_personal(str(tmp_path / "chua-co"), str(tmp_path / "y.zip"))
    monkeypatch.setenv("WS_AGENT_VOICE_STUDIO", str(tmp_path / "chua-co"))
    with pytest.raises(station.StationMissing, match="Có dữ liệu cũ"):
        station.backup(str(tmp_path / "z.zip"))


def test_doctor_silent_without_opcos_var(bare_repo):
    assert "opcos-station" not in by_name(doctor.run_checks())


def test_doctor_silent_when_station_env_set(bare_repo, tmp_path, monkeypatch):
    opcos_ws(tmp_path, monkeypatch)
    monkeypatch.setenv("WS_AGENT_VOICE_STUDIO", str(tmp_path / "chon"))
    assert "opcos-station" not in by_name(doctor.run_checks())


def test_doctor_silent_when_local_config_chose(bare_repo, tmp_path, monkeypatch):
    opcos_ws(tmp_path, monkeypatch)
    (bare_repo / "studio.local.json").write_text(
        json.dumps({"mode": "separate", "station_path": str(tmp_path / "chon")}), encoding="utf-8")
    assert "opcos-station" not in by_name(doctor.run_checks())


def test_doctor_notes_opcos_dir_without_marker(bare_repo, tmp_path, monkeypatch):
    ws = opcos_ws(tmp_path, monkeypatch, marked=False)
    c = by_name(doctor.run_checks())["opcos-station"]
    assert c["level"] == "warn" and str(ws) in c["detail"] + c["hint"]
    assert "chưa là trạm" in c["detail"] + c["hint"]


def test_doctor_has_no_station_source_warning(bare_repo, sandbox_home):
    names = by_name(doctor.run_checks())
    assert "station-source" not in names
    assert "legacy-workspace" not in names


def _singular_station(repo):
    d = repo / "workspace"
    (d / "omnivoice" / "voices").mkdir(parents=True)
    (d / "station.json").write_text("{}", encoding="utf-8")
    return d


def test_doctor_warns_when_the_station_still_uses_the_singular_name(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / "voice_studio").mkdir(parents=True)
    (r / "pyproject.toml").write_text("", encoding="utf-8")
    (r / ".git").write_text("gitdir: fixture\n", encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(r))
    _singular_station(r)
    c = by_name(doctor.run_checks())["legacy-workspace"]
    assert c["level"] == "warn" and "workspaces" in c["hint"]


def test_doctor_warns_when_both_layouts_exist(embedded_repo):
    _singular_station(embedded_repo)
    c = by_name(doctor.run_checks())["legacy-workspace"]
    assert c["level"] == "warn" and "workspaces" in c["hint"]


def test_doctor_tracked_check_covers_the_singular_name(embedded_repo):
    git(embedded_repo, "init")
    (embedded_repo / "workspace").mkdir()
    (embedded_repo / "workspace" / "station.json").write_text("{}", encoding="utf-8")
    git(embedded_repo, "add", "-f", "workspace/station.json")
    assert by_name(doctor.run_checks())["git-tracked"]["level"] == "error"


# ── init: trạm nhúng cũ có dữ liệu, chưa ghi lựa chọn, máy có OPCOS_WORKSPACES ────────────────

@pytest.fixture
def old_data_repo(tmp_path, monkeypatch, live):
    """Repo có trạm nhúng `workspaces/` ĐÃ mang dấu + `.env`, CHƯA có studio.local.json; máy đặt OPCOS_WORKSPACES."""
    r = tmp_path / "repo"
    (r / "voice_studio").mkdir(parents=True)
    (r / "pyproject.toml").write_text("", encoding="utf-8")
    shutil.move(str(live), str(r / "workspaces"))
    (r / ".env").write_text("HF_TOKEN=gia\n", encoding="utf-8")
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(r))
    ws = tmp_path / "opcos-ws"
    ws.mkdir()
    monkeypatch.setenv("OPCOS_WORKSPACES", str(ws))
    monkeypatch.chdir(tmp_path)               # một lỗi (đường gõ tương đối) không được ghi vào cây repo đang test
    return r


def _scripted(*items):
    """Hàm hỏi giả: ghi lại câu hỏi; phần tử là ngoại lệ thì ném, hết câu trả lời thì nổ."""
    it = iter(items)
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        try:
            val = next(it)
        except StopIteration:
            raise AssertionError("hỏi nhiều hơn dự kiến: " + prompt)
        if isinstance(val, type) and issubclass(val, BaseException):
            raise val
        return val
    ask.prompts = prompts
    return ask


def _hashes(root):
    import hashlib
    out = {}
    for dp, _d, fn in os.walk(root):
        for n in fn:
            p = os.path.join(dp, n)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = hashlib.sha256(Path(p).read_bytes()).hexdigest()
    return out


def _kept(before, after):
    """Mọi file có sẵn còn nguyên nội dung (`init` được thêm file mẫu thiếu, không được đổi/xoá file có sẵn;
    `station.json` được cập nhật nên bỏ qua)."""
    return all(after.get(k) == v for k, v in before.items() if k != "station.json")


def _local(repo):
    return json.loads((repo / "studio.local.json").read_text(encoding="utf-8"))


def test_init_old_station_chuyen_then_yes_moves_it_with_two_questions(old_data_repo, tmp_path):
    """`chuyen` then `y` ⇒ embedded is written, then the move goes through the `migrate` path; 2 questions; hashes match."""
    before = _hashes(old_data_repo / "workspaces")
    ask = _scripted("chuyen", "y")
    res = station.do_init(ask=ask)
    oc = tmp_path / "opcos-ws" / STATION_REL
    assert len(ask.prompts) == 2 and "y/N" in ask.prompts[1] and str(oc) in ask.prompts[1]
    assert res["mode"] == "separate" and os.path.normcase(res["station"]) == os.path.normcase(str(oc))
    assert not (old_data_repo / "workspaces").exists()
    after = _hashes(oc)
    for rel, digest in before.items():
        if rel != "station.json":                      # station.json đổi `mode` (so như JSON ở dưới)
            assert after[rel] == digest, rel
    assert json.loads((oc / "station.json").read_text(encoding="utf-8"))["mode"] == "separate"
    assert _local(old_data_repo)["mode"] == "separate"
    assert os.path.normcase(_local(old_data_repo)["station_path"]) == os.path.normcase(str(oc))
    assert (tmp_path / "home" / ".secret" / "voice-studio" / ".env").read_text(encoding="utf-8") == "HF_TOKEN=gia\n"


@pytest.mark.parametrize("answer", ["n", "", "khong", EOFError])
def test_init_old_station_chuyen_then_decline_keeps_it_with_exit_0(answer, old_data_repo, tmp_path, capsys):
    """`n`/Enter/EOF ở y/N ⇒ giữ (đã ghi embedded), 0 byte dời, không lỗi, một dòng chỉ lệnh `migrate`."""
    before = _hashes(old_data_repo / "workspaces")
    ask = _scripted("chuyen", answer)
    res = station.do_init(ask=ask)
    assert len(ask.prompts) == 2
    assert res["mode"] == "embedded"
    assert _local(old_data_repo)["mode"] == "embedded"
    after = _hashes(old_data_repo / "workspaces")
    assert _kept(before, after)
    assert not (tmp_path / "opcos-ws" / STATION_REL).exists()
    assert (old_data_repo / ".env").is_file()
    assert "migrate --to separate" in capsys.readouterr().err


def test_init_old_station_chuyen_into_a_non_empty_target_is_code_2_before_the_y_n_question(old_data_repo, tmp_path):
    """Target không rỗng ⇒ mã 2 TRƯỚC câu y/N; trạm cũ đã ghi embedded vẫn dùng được."""
    oc = tmp_path / "opcos-ws" / STATION_REL
    oc.mkdir(parents=True)
    (oc / "co-san.txt").write_text("x", encoding="utf-8")
    before = _hashes(old_data_repo / "workspaces")
    ask = _scripted("chuyen")
    with pytest.raises(station.ContractError, match="không rỗng"):
        station.do_init(ask=ask)
    assert len(ask.prompts) == 1                           # KHÔNG có câu y/N
    assert _local(old_data_repo)["mode"] == "embedded"
    after = _hashes(old_data_repo / "workspaces")
    assert _kept(before, after)
    assert sorted(os.listdir(oc)) == ["co-san.txt"]


def test_init_old_station_dry_run_with_chuyen_prints_the_plan_and_writes_nothing(old_data_repo, tmp_path, capsys):
    """`--dry-run` + chuyển ⇒ in "sẽ dời", 0 byte dời, không ghi studio.local.json."""
    snap = _hashes(old_data_repo)
    ask = _scripted("chuyen")
    res = station.do_init(ask=ask, dry_run=True)
    station._print_init(res)
    err = capsys.readouterr().err
    assert len(ask.prompts) == 1
    assert "sẽ dời" in err and str(tmp_path / "opcos-ws" / STATION_REL) in err
    assert not (old_data_repo / "studio.local.json").exists()
    assert not (tmp_path / "opcos-ws" / STATION_REL).exists()
    assert _hashes(old_data_repo) == snap


def test_init_old_station_ctrl_c_at_the_y_n_question_propagates_and_moves_nothing(old_data_repo, tmp_path):
    """Ctrl+C ở y/N ⇒ lan ra (contract.run đổi thành mã 2); embedded đã ghi, 0 byte dời."""
    before = _hashes(old_data_repo / "workspaces")
    with pytest.raises(KeyboardInterrupt):
        station.do_init(ask=_scripted("chuyen", KeyboardInterrupt))
    assert _local(old_data_repo)["mode"] == "embedded"
    assert _kept(before, _hashes(old_data_repo / "workspaces"))
    assert not (tmp_path / "opcos-ws" / STATION_REL).exists()


def test_init_old_station_yes_keeps_it_and_the_second_run_is_silent_and_never_asks(old_data_repo, capsys):
    """`--yes` giữ trạm cũ (ghi embedded); init lần hai: 0 câu, không dòng `migrate`."""
    res = station.do_init(yes=True)
    err = capsys.readouterr().err
    assert res["mode"] == "embedded" and _local(old_data_repo)["mode"] == "embedded"
    assert "migrate --to separate" in err
    assert not (old_data_repo.parent / "opcos-ws" / STATION_REL).exists()
    res2 = station.do_init(ask=_scripted())
    assert res2["mode"] == "embedded"
    assert "migrate --to separate" not in capsys.readouterr().err


def test_init_old_station_dry_run_with_yes_prints_the_keep_plan_and_writes_nothing(old_data_repo, capsys):
    """`--dry-run --yes` trên trạm nhúng cũ có dữ liệu ⇒ kế hoạch 'giữ', 0 byte, không ghi studio.local.json."""
    snap = _hashes(old_data_repo)
    res = station.do_init(yes=True, dry_run=True, ask=_scripted())
    station._print_init(res)
    assert res["mode"] == "embedded" and res["dry_run"] is True
    assert not (old_data_repo / "studio.local.json").exists()
    assert _hashes(old_data_repo) == snap
    assert "migrate --to separate" in capsys.readouterr().err


@pytest.mark.parametrize("how", ["yes", "chuyen-then-y"])
def test_init_old_station_with_opcos_workspaces_pointing_at_a_file_is_code_2(how, old_data_repo, tmp_path, monkeypatch):
    """The old station is kept data-wise, but a broken variable is still the caller's error: exit code 2 naming it,
    before any question, nothing written (no hint to run a `migrate` that cannot work)."""
    f = tmp_path / "la-file"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setenv("OPCOS_WORKSPACES", str(f))
    before = _hashes(old_data_repo)
    ask = _scripted("chuyen", "y")
    with pytest.raises(station.ContractError, match="OPCOS_WORKSPACES"):
        station.do_init(yes=True, ask=ask) if how == "yes" else station.do_init(ask=ask)
    assert ask.prompts == []                           # the error comes before any question
    assert not (old_data_repo / "studio.local.json").exists()
    assert _hashes(old_data_repo) == before


def test_init_old_station_with_opcos_workspaces_pointing_at_a_file_cli_is_code_2_without_traceback(
        old_data_repo, tmp_path, monkeypatch, capsys):
    f = tmp_path / "la-file"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setenv("OPCOS_WORKSPACES", str(f))
    rc = cli.main(["init", "--yes", "--json"])
    out, err = capsys.readouterr()
    assert rc == 2 and "Traceback" not in err
    assert "OPCOS_WORKSPACES" in last_json(out)["error"]


# ── a junction into the source station must be refused by real path (before any question, nothing moved) ──────

def _junction(link, target):
    if os.name != "nt":
        pytest.skip("junctions are a Windows feature")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("mklink /J is not available here: " + (r.stderr or r.stdout).strip())


def test_migrate_refuses_a_target_that_reaches_the_source_through_a_junction(embedded_repo, tmp_path):
    jn = tmp_path / "jn"
    _junction(jn, embedded_repo / "workspaces")
    before = _hashes(embedded_repo)
    with pytest.raises(station.ContractError, match="nằm trong"):
        station.migrate_to_separate(str(jn / "x"))
    assert _hashes(embedded_repo) == before
    assert not (embedded_repo / "workspaces" / "x").exists()


def test_init_move_into_a_junction_that_reaches_the_source_is_code_2_before_the_y_n_question(
        old_data_repo, tmp_path, monkeypatch):
    sub = old_data_repo / "workspaces" / "sub"
    sub.mkdir()
    jn = tmp_path / "jn"
    _junction(jn, sub)
    monkeypatch.setenv("OPCOS_WORKSPACES", str(jn))
    before = _hashes(old_data_repo / "workspaces")
    ask = _scripted("chuyen")
    with pytest.raises(station.ContractError, match="nằm trong"):
        station.do_init(ask=ask)
    assert len(ask.prompts) == 1                                  # no y/N question
    assert _kept(before, _hashes(old_data_repo / "workspaces"))


# ── studio.local.json must not point at the target before the move has finished ─────────────────────────────

def test_a_failed_move_leaves_the_recorded_choice_untouched(embedded_repo, tmp_path, monkeypatch):
    def fail(src, dst):
        raise station.ContractError("không dời được (giả)")
    monkeypatch.setattr(station, "_move_tree", fail)
    local = embedded_repo / "studio.local.json"
    before = local.read_bytes()
    with pytest.raises(station.ContractError, match="giả"):
        station.migrate_to_separate(str(tmp_path / "dich"))
    assert local.read_bytes() == before and json.loads(before)["mode"] == "embedded"
    assert (embedded_repo / "workspaces" / "station.json").is_file()


# ── migrate: an exception after moving the tree restores the previous installation ─────

def _migration_file_state(repo):
    """Synthetic fixture state; compare .env by digest without printing its contents."""
    dirs = sorted(str(p.relative_to(repo)) for p in repo.rglob("*") if p.is_dir())
    return _hashes(repo), dirs


def _migration_writer_fault(monkeypatch, path, phase, action):
    """Inject at a real file handle; keep all other opens and writes real."""
    real_open = open
    fired = []

    class Writer:
        def __init__(self, handle):
            self.handle = handle

        def __getattr__(self, name):
            return getattr(self.handle, name)

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def write(self, data):
            if not fired:
                if phase == "before":
                    fired.append(True)
                    action()
                elif phase == "partial":
                    fired.append(True)
                    return self.handle.write(data[:7])
                elif phase == "unknown":
                    self.handle.write(data[:7])
                    self.handle.flush()
                    fired.append(True)
                    action()
            result = self.handle.write(data)
            return result

        def truncate(self, *args):
            if not fired and phase == "truncate":
                fired.append(True)
                action()
            return self.handle.truncate(*args)

        def flush(self):
            result = self.handle.flush()
            if not fired and phase in ("after", "flush"):
                fired.append(True)
                action()
            return result

    def instrumented(name, mode="r", *args, **kwargs):
        if (phase == "open" and not fired and Path(name) == path
                and ("w" in mode or "+" in mode)):
            fired.append(True)
            action()
        handle = real_open(name, mode, *args, **kwargs)
        if Path(name) == path and ("w" in mode or "+" in mode):
            return Writer(handle)
        return handle

    monkeypatch.setattr(station, "open", instrumented, raising=False)
    return fired


def test_migrate_post_move_preserves_same_inode_edit(embedded_repo, tmp_path, monkeypatch):
    local = embedded_repo / "studio.local.json"
    target = tmp_path / "destination"
    foreign = b"concurrent synthetic config edit"
    original_id = local.stat().st_ino

    def edit_then_fail():
        local.write_bytes(foreign)
        assert local.stat().st_ino == original_id
        raise OSError("same-inode-fault")

    fired = _migration_writer_fault(monkeypatch, target / "station.json", "before", edit_then_fail)
    with pytest.raises(station.ContractError, match="same-inode-fault"):
        station.migrate_to_separate(str(target))
    assert fired
    assert local.read_bytes() == foreign
    assert target.is_dir()  # retain the data referenced by the un-restorable config


@pytest.mark.parametrize("absent", [False, True], ids=["replacement", "create-race"])
def test_migrate_post_move_refuses_metadata_race_at_open(
        absent, embedded_repo, tmp_path, monkeypatch):
    local = embedded_repo / "studio.local.json"
    if absent:
        local.unlink()
    foreign = b"concurrent synthetic replacement"
    real_open = open
    fired = []

    def replace_at_open(path, mode="r", *args, **kwargs):
        if Path(path) == local and ("w" in mode or "+" in mode) and not fired:
            replacement = tmp_path / "replacement"
            replacement.write_bytes(foreign)
            os.replace(replacement, local)
            fired.append(True)  # a completed replacement, not a Windows sharing violation
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(station, "open", replace_at_open, raising=False)
    target = tmp_path / "destination"
    with pytest.raises(station.ContractError):
        station.migrate_to_separate(str(target))
    assert fired
    assert local.read_bytes() == foreign
    assert target.is_dir()


@pytest.mark.parametrize("phase", ["partial", "truncate", "flush", "unknown"])
def test_migrate_post_move_real_writer_failure(phase, embedded_repo, tmp_path, monkeypatch):
    before = _migration_file_state(embedded_repo)
    partial_digest = []

    def fail():
        if phase == "unknown":
            partial_digest.append(station._sha256(embedded_repo / "studio.local.json"))
        raise OSError("real-writer-fault")

    fired = _migration_writer_fault(monkeypatch, embedded_repo / "studio.local.json", phase, fail)
    target = tmp_path / "destination"
    error_type = station.ContractError if phase == "unknown" else OSError
    with pytest.raises(error_type, match="short write" if phase == "partial" else "real-writer-fault"):
        station.migrate_to_separate(str(target))
    assert fired
    if phase == "unknown":
        assert station._sha256(embedded_repo / "studio.local.json") == partial_digest[0]
        assert target.is_dir()
        return
    assert _migration_file_state(embedded_repo) == before
    assert not target.exists()


@pytest.mark.parametrize("empty_target", [False, True], ids=["absent-target", "empty-target"])
@pytest.mark.parametrize("point", ["env-before", "env-after", "env-partial", "config-before",
                                   "config-after", "config-partial", "marker-before", "marker-after", "marker-partial"])
def test_migrate_post_move_failure_restores_or_preserves_ambiguous_data(
        point, empty_target, embedded_repo, tmp_path, monkeypatch):
    target = tmp_path / "destination"
    if empty_target:
        target.mkdir()
    local = embedded_repo / "studio.local.json"
    local.write_bytes(b'{"mode":"embedded","station_path":"workspaces","custom":"kept"}\r\n')
    marker = embedded_repo / "workspaces" / "station.json"
    marker.write_bytes(b'{ "contract":"1.0.0", "mode":"embedded", "custom":true }\r\n')
    before = _migration_file_state(embedded_repo)
    original_tree = _hashes(embedded_repo / "workspaces")
    destination_env = tmp_path / "home" / ".secret" / "voice-studio" / ".env"
    failure = OSError("primary-post-move-failure")
    move_file = station._move_file

    def fail():
        raise failure

    fired = []
    if point.startswith(("config", "marker")):
        path = local if point.startswith("config") else target / "station.json"
        fired = _migration_writer_fault(monkeypatch, path, point.split("-")[1], fail)

    def move(src, dst):
        if point == "env-before":
            fired.append(True)
            raise failure
        if point == "env-partial":
            Path(dst).write_bytes(Path(src).read_bytes()[:7])
            fired.append(True)
            raise failure
        move_file(src, dst)
        if point == "env-after" and Path(src) == embedded_repo / ".env":
            fired.append(True)
            raise failure

    monkeypatch.setattr(station, "_move_file", move)
    ambiguous = point in ("env-before", "env-partial")
    error_type = station.ContractError if ambiguous else OSError
    with pytest.raises(error_type) as got:
        station.migrate_to_separate(str(target))
    assert fired
    if ambiguous:
        assert "primary-post-move-failure" in str(got.value)
        assert "hoàn tác không trọn" in str(got.value)
        assert str(destination_env) in str(got.value)
        assert _hashes(embedded_repo)[".env"] == before[0][".env"]
        assert destination_env.is_file()
        assert destination_env.stat().st_size == (7 if point == "env-partial" else 0)
        if point == "env-partial":
            fixture_prefix = (embedded_repo / ".env").read_bytes()[:7]
            assert station._sha256(destination_env) == hashlib.sha256(fixture_prefix).hexdigest()
        assert _hashes(target) == original_tree
        assert not (embedded_repo / "workspaces").exists()
        return
    if point.endswith("partial") and not point.startswith("env"):
        assert str(got.value) == "metadata short write"
    else:
        assert got.value is failure
    assert _migration_file_state(embedded_repo) == before
    assert not destination_env.exists()
    assert target.is_dir() and not any(target.iterdir()) if empty_target else not target.exists()


@pytest.mark.parametrize("env_present", [False, True], ids=["without-env", "with-env"])
@pytest.mark.parametrize("config_bytes,marker_bytes", [
    (None, b'{"mode":"embedded","custom":true}\n'),
    (b'{"mode":"embedded"}\n', None),
    (b'not-json\r\n', b'not-json-marker\r\n'),
    (b'', b''),
], ids=["absent-config", "absent-marker", "malformed-json", "empty-files"])
def test_migrate_post_move_failure_preserves_metadata_or_reports_incomplete_creation(
        config_bytes, marker_bytes, env_present, embedded_repo, tmp_path, monkeypatch):
    local = embedded_repo / "studio.local.json"
    marker = embedded_repo / "workspaces" / "station.json"
    for path, content in ((local, config_bytes), (marker, marker_bytes)):
        if content is None:
            path.unlink()
        else:
            path.write_bytes(content)
    if not env_present:
        (embedded_repo / ".env").unlink()
    before = _migration_file_state(embedded_repo)
    original_tree = _hashes(embedded_repo / "workspaces")
    retained_config = []

    def fail():
        retained_config.append(station._sha256(local))
        raise OSError("primary-config-failure")

    fired = _migration_writer_fault(monkeypatch, local, "after", fail)
    target = tmp_path / "destination"
    error_type = station.ContractError if config_bytes is None else OSError
    with pytest.raises(error_type, match="primary-config-failure") as got:
        station.migrate_to_separate(str(target))
    assert fired
    if config_bytes is None:
        assert "hoàn tác không trọn" in str(got.value)
        assert str(local) in str(got.value)
        assert station._sha256(local) == retained_config[0]
        assert json.loads(local.read_bytes())["station_path"] == str(target)
        assert _hashes(target) == original_tree
        assert not (embedded_repo / "workspaces").exists()
        moved_env = tmp_path / "home" / ".secret" / "voice-studio" / ".env"
        assert moved_env.exists() is env_present
        if env_present:
            assert station._sha256(moved_env) == before[0][".env"]
        return
    assert _migration_file_state(embedded_repo) == before
    assert not target.exists()
    assert not (tmp_path / "home" / ".secret" / "voice-studio" / ".env").exists()


@pytest.mark.parametrize("collision", ["source-tree", "source-env", "config", "marker"])
def test_migrate_post_move_rollback_preserves_newly_appearing_data(
        collision, embedded_repo, tmp_path, monkeypatch):
    target = tmp_path / "destination"
    ws = embedded_repo / "workspaces"
    local = embedded_repo / "studio.local.json"
    destination_env = tmp_path / "home" / ".secret" / "voice-studio" / ".env"
    original_data = _hashes(ws)
    foreign = b"new synthetic data must survive"
    affected = None
    def fail():
        nonlocal affected
        if collision == "source-tree":
            ws.mkdir()
            affected = ws / "new.txt"
            affected.write_bytes(foreign)
        elif collision == "source-env":
            affected = embedded_repo / ".env"
            affected.write_bytes(foreign)
        else:
            affected = local if collision == "config" else target / "station.json"
            replacement = tmp_path / "replacement"
            replacement.write_bytes(foreign)
            os.replace(replacement, affected)
        raise OSError("primary-config-failure")

    phase = "open" if collision == "config" else "before"
    fired = _migration_writer_fault(monkeypatch, local, phase, fail)
    with pytest.raises(station.ContractError) as got:
        station.migrate_to_separate(str(target))
    assert "primary-config-failure" in str(got.value) and "hoàn tác" in str(got.value)
    assert fired
    if collision == "marker":
        affected = ws / "station.json" if ws.exists() else target / "station.json"
    assert station._sha256(affected) == hashlib.sha256(foreign).hexdigest()
    data_home = target
    assert _hashes(data_home)["omnivoice/voices/demo.wav"] == original_data["omnivoice/voices/demo.wav"]
    if collision == "source-env":
        assert destination_env.is_file()


def test_migrate_post_move_refuses_a_new_secret_destination(embedded_repo, tmp_path, monkeypatch):
    secret_dir = tmp_path / "home" / ".secret" / "voice-studio"
    destination_env = secret_dir / ".env"
    foreign = b"new synthetic secret fixture"
    mkdir = station.os.makedirs

    def create_foreign(path, *args, **kwargs):
        result = mkdir(path, *args, **kwargs)
        if Path(path) == secret_dir and not destination_env.exists():
            destination_env.write_bytes(foreign)
        return result

    monkeypatch.setattr(station.os, "makedirs", create_foreign)
    target = tmp_path / "destination"
    before = _migration_file_state(embedded_repo)
    with pytest.raises(station.ContractError, match="đã có"):
        station.migrate_to_separate(str(target))
    assert _migration_file_state(embedded_repo) == before
    assert station._sha256(destination_env) == hashlib.sha256(foreign).hexdigest()
    assert not target.exists()


@pytest.mark.parametrize("rollback_step", ["tree", "env"])
def test_migrate_post_move_reports_original_and_rollback_errors(
        rollback_step, embedded_repo, tmp_path, monkeypatch):
    target = tmp_path / "destination"
    local = embedded_repo / "studio.local.json"
    original_tree = _hashes(embedded_repo / "workspaces")
    move_tree, move_file = station._move_tree, station._move_file
    calls = {"tree": 0, "env": 0}

    def tree(src, dst):
        calls["tree"] += 1
        if rollback_step == "tree" and calls["tree"] == 2:
            raise OSError("rollback-tree-failure")
        move_tree(src, dst)

    def env(src, dst):
        calls["env"] += 1
        if rollback_step == "env" and calls["env"] == 2:
            raise OSError("rollback-env-failure")
        move_file(src, dst)

    def fail():
        raise OSError("primary-config-failure")

    monkeypatch.setattr(station, "_move_tree", tree)
    monkeypatch.setattr(station, "_move_file", env)
    fired = _migration_writer_fault(monkeypatch, local, "before", fail)
    with pytest.raises(station.ContractError) as got:
        station.migrate_to_separate(str(target))
    message = str(got.value)
    assert "primary-config-failure" in message and "rollback-" + rollback_step + "-failure" in message
    assert fired
    data_home = target
    assert _hashes(data_home) == original_tree


@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit])
def test_migrate_post_move_rolls_back_control_flow_exceptions(
        error_type, embedded_repo, tmp_path, monkeypatch):
    before = _migration_file_state(embedded_repo)
    local = embedded_repo / "studio.local.json"
    failure = error_type("synthetic interruption")

    def fail():
        raise failure

    fired = _migration_writer_fault(monkeypatch, local, "after", fail)
    target = tmp_path / "destination"
    with pytest.raises(error_type) as got:
        station.migrate_to_separate(str(target))
    assert got.value is failure
    assert fired
    assert _migration_file_state(embedded_repo) == before
    assert not target.exists()


def test_migrate_post_move_reports_failure_restoring_an_empty_target(embedded_repo, tmp_path, monkeypatch):
    target = tmp_path / "destination"
    target.mkdir()
    before = _migration_file_state(embedded_repo)
    mkdir = station.os.makedirs

    def fail_move(*_args):
        raise OSError("primary-move-failure")

    def fail_restore(path, *args, **kwargs):
        if Path(path) == target:
            raise OSError("rollback-empty-target-failure")
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(station, "_move_tree", fail_move)
    monkeypatch.setattr(station.os, "makedirs", fail_restore)
    with pytest.raises(station.ContractError) as got:
        station.migrate_to_separate(str(target))
    assert "primary-move-failure" in str(got.value)
    assert "rollback-empty-target-failure" in str(got.value)
    assert _migration_file_state(embedded_repo) == before
