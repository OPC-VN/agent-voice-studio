"""_env.py — MỘT nơi duy nhất trong package quyết định trạm giọng, kho giọng, BGM và ffmpeg nằm ở đâu.

Package sống trong repo; trạm giọng (venv, model, giọng cá nhân, nhạc nền, output) sống trên
máy người dùng. Hai bên không được giả định vị trí của nhau — mọi đường dẫn đi qua các hàm
dưới đây, đọc biến môi trường MỖI LẦN gọi (không đóng băng lúc import).

Biến hợp đồng (tên mới trước, tên cũ đọc được để tương thích):

    WS_AGENT_VOICE_STUDIO  gốc trạm giọng
    VOICE_STATION          tên cũ chỉ gốc trạm, đọc kèm cảnh báo
    OMNIVOICE_DIR          thư mục engine; gốc trạm được phân giải riêng
    VOICES_DIR         kho PHẲNG kiểu cũ              (mặc định <engine>/voices; chỉ còn để đọc/ghi trạm cũ)
    VOICE_BGM_DIR      thư viện nhạc nền              (mặc định $VOICE_STATION/music/library)
    VOICE_BGM          file nhạc nền cho lần ghép hiện tại (rỗng = không trộn)
    VOICE_BGM_VOL      âm lượng nhạc nền              (mặc định 0.10)
    FFMPEG_DIR         thư mục chứa ffmpeg/ffprobe    (rỗng = tìm trên PATH)
    VOICE_STUDIO_WORK  scratch / output tạm            (mặc định $VOICE_STATION/out)

Cây trạm kiểu mới (station.json 1.2): `profiles/<tên>/{voice,raw,lab,report,products}` · `music/{library,
channels,generated}` · `out/` · `archive/`. Clip tham chiếu của một giọng nằm ở `profiles/<tên>/voice/`; trạm
cũ (kho phẳng `<engine>/voices`) vẫn đọc/ghi được cho tới khi chạy `voice-studio station migrate-layout`.

`NEWS_BGM`, `NEWS_BGM_VOL`, `NEWS_BGM_DIR` là tên cũ của ba biến BGM: vẫn đọc được trong
MỘT phiên bản, kèm DeprecationWarning, rồi sẽ bị bỏ.

Hai chế độ cài (F17) dùng chung MỘT thứ tự phân giải trạm — `resolve_station()`:

    --station → WS_AGENT_VOICE_STUDIO → pháp nhân được chọn → VOICE_STATION
    → studio.local.json → bộ phân giải OpcOS → workspaces/ của checkout Git

`<repo>` là bản clone đã `pip install -e` (có `pyproject.toml` cạnh package); đặt
`VOICE_STUDIO_REPO` để trỏ tường minh. Cài dạng wheel thì không có repo ⇒ không có tầng repo,
và thiếu cả biến lẫn cấu hình thì `station_dir()` báo mã 3 (không tự tạo thư mục nào ở thư mục cá nhân).
`station.json` ở gốc trạm có thể khai `engine_dir`, `profiles_dir`, `music_dir`, `bgm_dir` (tương đối theo gốc trạm).

Máy có OpcOS: venv engine và mô hình dọn giọng được cài ở `runtime/` (hợp đồng `runtime-resource-v1`):

    $OPCOS_RUNTIME → $OPCOS_ROOT/runtime → (`~/OpcOS/paths.json` có ⇒ `~/OpcOS/runtime`) → không có

    R/venvs/agent-voice-studio/omnivoice   venv engine           (`engine_venv()`)
    R/venvs/agent-voice-studio/sep|cv      venv dọn giọng         (`clean/clean_voice.py`, tự chứa)
    R/engines/agent-voice-studio/clean     mô hình dọn giọng      (`models/`, `checkpoints/`)

Không có gốc nào (plugin cài lẻ, CI) thì dùng đích cũ trong trạm — không phải lỗi (`RT_NO_OPCOS`).

Biến cấu hình đi theo thứ tự riêng: biến môi trường thật → `<repo>/.env` (**chỉ** khi
`studio.local.json: mode = embedded`) → chưa đặt. Chế độ `separate` KHÔNG bao giờ tự nạp
`.env`: ở đó repo có thể là bản public của chính người dùng, và tự nạp một file nằm trong
repo là mở cửa cho nó. `.env` giữ ĐƯỜNG DẪN và cấu hình máy, không bao giờ giữ token —
khuôn tên biến ở `<repo>/.env.example`.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from importlib.resources import files
from pathlib import Path

LOCAL_CONFIG = "studio.local.json"
STATION_REPO_KEY = "agent-voice-studio"
STATION_ENV = "WS_AGENT_VOICE_STUDIO"
ENGINE_ENV = "OMNIVOICE_DIR"
ENGINE_ENV_NOTICE = f"{ENGINE_ENV} chỉ còn trỏ thư mục engine, không chọn trạm."
STALE_ENGINE_ENV = "WS_STALE_ENGINE_DIR"
STALE_ENGINE_HINT = f"Sửa {ENGINE_ENV} thành thư mục engine hiện tại hoặc gỡ biến để dùng cấu hình trạm."
_CACHE_PATHS = ("/.claude/plugins/cache/", "/.codex/plugins/",
                "/.gemini/config/plugins/", "/site-packages/")
_station_override = ContextVar("station_override", default=None)
WORKSPACE = "workspaces"                 # trạm NHÚNG trong repo: chính `<repo>/workspaces` (nhãn nguồn phân giải)
LEGACY_WORKSPACE = "workspace"           # tên số ít cũ: chỉ còn được NHẬN, không bao giờ được tạo
STATION_FILE = "station.json"
PROFILES_DIRNAME = "profiles"            # kiểu mới: profiles/<tên>/{voice,raw,lab,report,products}
MUSIC_DIRNAME = "music"                  # music/{library,channels,generated}
ARCHIVE_DIRNAME = "archive"              # archive/<ngày>-<slug>/ — KHÔNG nằm trong profiles/ (sẽ thành một "giọng")
ENV_FILE = ".env"
ENV_EXAMPLE = ".env.example"
# Hợp đồng F17 — tên chế độ dùng chung với `agent-marketing-team`, `agent-video-studio`.
MODES = ("embedded", "separate")

_LEGACY = {
    "VOICE_BGM": "NEWS_BGM",
    "VOICE_BGM_VOL": "NEWS_BGM_VOL",
    "VOICE_BGM_DIR": "NEWS_BGM_DIR",
}

# Các tên KHÔNG BAO GIỜ được đọc từ `<repo>/.env`, vì chúng quay ngược lại chính cái đã
# quyết định có đọc `.env` hay không:
#   VOICE_STUDIO_REPO — nói repo nằm đâu, mà `.env` nằm TRONG repo. Đọc là đệ quy vô hạn.
#   WS_AGENT_VOICE_STUDIO, VOICE_STATION — nói TRẠM NÀY nằm đâu. `.env` chỉ được nạp khi chế độ là
#     `embedded`, tức là trạm đã được chốt ở `<repo>/workspaces/`; để một dòng trong file đó
#     trỏ trạm đi nơi khác là tự tạo ra đúng cái "hai nguồn sự thật" mà cả bộ cài này sinh
#     ra để chặn. Trỏ trạm đi chỗ khác là việc của biến môi trường thật, hoặc của `migrate`.
#   OMNIVOICE_DIR — thư mục engine, vẫn chỉ đọc từ môi trường thật.
_NEVER_FROM_DOTENV = frozenset({"VOICE_STUDIO_REPO", STATION_ENV, "VOICE_STATION", ENGINE_ENV})


_warned = set()


def reset_deprecation_warnings():
    """Quên danh sách tên cũ đã cảnh báo — chỉ dùng trong test (mỗi test là một 'tiến trình')."""
    _warned.clear()


def _note_once(key, text):
    """Một dòng thông tin ra stderr, MỘT lần cho mỗi `key` trong mỗi tiến trình (stdout giữ cho JSON)."""
    if key not in _warned:
        _warned.add(key)
        print(text, file=sys.stderr, flush=True)


def engine_env_parent(station=None, *, entity=None):
    """Cha của thư mục engine để gợi ý chuyển biến khi chưa chỉ rõ trạm."""
    if entity is not None:
        return None
    value = env(ENGINE_ENV)
    if value and not (station or _station_override.get() or env(STATION_ENV) or env("VOICE_STATION")):
        return Path(_expand(value)).parent
    return None


def note_engine_env(station=None, *, entity=None):
    parent = engine_env_parent(station, entity=entity)
    if parent is not None:
        _note_once("engine-env", f"[WARN] env-name {ENGINE_ENV_NOTICE} Để giữ trạm cũ, đặt:\n"
                                 f"{STATION_ENV}={parent}")


def _deprecated(old, new):
    """Cảnh báo tên cũ **một lần cho mỗi tên, mỗi tiến trình**."""
    if old not in _warned:
        _warned.add(old)
        warnings.warn(
            f"Biến {old} đã đổi tên thành {new}; tên cũ còn đọc được một phiên bản nữa.",
            DeprecationWarning, stacklevel=4)


def env(name):
    """Đọc biến `name`: `os.environ` → `<repo>/.env` (CHỈ chế độ embedded) → None.

    Bỏ khoảng trắng; rỗng coi như chưa đặt. Biến môi trường thật LUÔN thắng `.env`: máy đã
    đặt biến (máy chạy lịch) không được để một file lạc vào repo cướp cấu hình.

    Nếu `name` có tên cũ và chỉ tên cũ được đặt: trả giá trị tên cũ + DeprecationWarning
    **một lần cho mỗi tên, mỗi tiến trình**. Một lượt dựng video đọc các biến này nhiều lần;
    cảnh báo mỗi lần gọi chỉ làm log pipeline ồn lên chứ không nói thêm được gì.
    """
    val = (os.environ.get(name) or "").strip()
    if val:
        return val
    old = _LEGACY.get(name)
    if old:
        oval = (os.environ.get(old) or "").strip()
        if oval:
            _deprecated(old, name)
            return oval
    if name in _NEVER_FROM_DOTENV:
        return None
    dot = read_env_file()
    val = (dot.get(name) or "").strip()
    if val:
        return val
    if old:
        oval = (dot.get(old) or "").strip()
        if oval:
            _deprecated(old, name)
            return oval
    return None


def _expand(p):
    return os.path.abspath(os.path.expanduser(p))


def repo_root():
    """Gốc bản clone repo nếu package được cài `-e` từ đó (hoặc VOICE_STUDIO_REPO); không thì None."""
    r = env("VOICE_STUDIO_REPO")
    if r:
        return _expand(r)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if (os.path.isfile(os.path.join(here, "pyproject.toml"))
            and os.path.isdir(os.path.join(here, "voice_studio"))):
        return here
    return None


def read_json(path):
    """-> (dict, lỗi|None). File không có ⇒ ({}, None); JSON hỏng ⇒ ({}, thông báo)."""
    if not path or not os.path.isfile(path):
        return {}, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return {}, f"{path}: {e}"
    if not isinstance(data, dict):
        return {}, f"{path}: không phải object JSON"
    return data, None


def local_config(repo=None):
    """Nội dung `<repo>/studio.local.json` (lựa chọn chế độ cài), {} nếu không có."""
    repo = repo or repo_root()
    return read_json(os.path.join(repo, LOCAL_CONFIG))[0] if repo else {}


def mode(repo=None):
    """Chế độ cài đã chọn: `embedded` · `separate` · None (chưa chạy `voice-studio init`)."""
    m = (local_config(repo).get("mode") or "").strip()
    return m if m in MODES else None


# ── biến cấu hình: os.environ → <repo>/.env (CHỈ chế độ embedded) ───────────────────────

def env_file(repo=None):
    """`<repo>/.env` khi và CHỈ KHI chế độ là `embedded` và file có thật; không thì None."""
    repo = repo or repo_root()
    if not repo or mode(repo) != "embedded":
        return None
    f = os.path.join(repo, ENV_FILE)
    return f if os.path.isfile(f) else None


def read_env_file(repo=None):
    """Đọc `<repo>/.env` thành dict. Định dạng tối giản, CỐ Ý không hỗ trợ gì thêm:
    `TEN=giá trị` mỗi dòng, bỏ qua dòng trống và dòng `#`, bỏ `export ` đầu dòng, gỡ một
    lớp nháy bao ngoài. Không nội suy `$BIEN`, không nối dòng — mỗi tính năng thêm là một
    cách nữa để một file text trở thành mã chạy được.

    Đọc lại MỖI LẦN gọi (không cache): người dùng sửa `.env` rồi chạy lệnh ngay là chuyện
    thường, và một cache ở đây nghĩa là họ sửa xong mà không có gì đổi.
    """
    f = env_file(repo)
    if not f:
        return {}
    out = {}
    try:
        text = open(f, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        if s.startswith("export "):
            s = s[len("export "):]
        name, _, value = s.partition("=")
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name:
            out[name] = value
    return out


def has_marker(path):
    """Thư mục có phải một trạm giọng không: có station.json, profiles/ (kiểu mới) hoặc omnivoice/voices/ (kiểu cũ)."""
    return bool(path) and (os.path.isfile(os.path.join(path, STATION_FILE)) or
                           os.path.isdir(os.path.join(path, PROFILES_DIRNAME)) or
                           os.path.isdir(os.path.join(path, "omnivoice", "voices")))


def opcos_base():
    """Giá trị `OPCOS_WORKSPACES` thành đường TUYỆT ĐỐI (`~` mở rộng, tương đối thì theo cwd lúc
    gọi); biến vắng hoặc rỗng ⇒ None. ĐÂY LÀ NƠI DUY NHẤT đọc biến này: `os.environ` thật, không
    qua `env()`/`.env` của repo — nó là con trỏ cấp máy."""
    base = (os.environ.get("OPCOS_WORKSPACES") or "").strip()
    if not base:
        return None
    return os.path.abspath(os.path.expanduser(base))


def opcos_configured():
    """Có con trỏ OpcOS trong môi trường tiến trình."""
    return bool(os.environ.get("OPCOS_ROOT", "").strip() or opcos_base())


def station_manifest_path() -> Path:
    """Ưu tiên tệp khai trạm của checkout, rồi dùng bản đi kèm gói đã cài."""
    checkout_manifest = Path(__file__).resolve().parents[1] / "workspace.station.json"
    if checkout_manifest.is_file() or (checkout_manifest.parent / ".git").exists():
        return checkout_manifest
    return Path(files("voice_studio") / "_data" / "workspace.station.json")


def opcos_dir():
    """Hỏi OpcOS đường đặt trạm, kể cả khi trạm chưa có. Cài riêng trả None."""
    from .contract import ContractError, StationMissing

    root = os.environ.get("OPCOS_ROOT", "").strip()
    if not root:
        base = opcos_base()
        if not base:
            return None
        root = os.path.dirname(base)
    resolver = Path(root).expanduser().absolute() / "system" / "operations" / "lib" / "ws_resolve.py"
    if not resolver.is_file():
        raise ContractError(f"WS_BAD_CONFIG: không tìm thấy bộ phân giải trạm OpcOS: {resolver}")

    manifest = station_manifest_path()
    child_env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    for name in (STATION_ENV, "VOICE_STATION"):
        child_env.pop(name, None)
    try:
        result = subprocess.run(
            [sys.executable, str(resolver), "station", STATION_REPO_KEY, "--manifest", str(manifest)],
            capture_output=True, encoding="utf-8", timeout=30,
            env=child_env,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
        raise ContractError(f"WS_BAD_CONFIG: không chạy được bộ phân giải trạm OpcOS: {exc}") from exc
    if result.returncode != 0:
        error = StationMissing if result.returncode == 3 else ContractError
        raise error(result.stderr or f"WS_BAD_CONFIG: bộ phân giải trạm thoát mã {result.returncode}")
    lines = result.stdout.splitlines()
    if len(lines) != 1 or not Path(lines[0]).is_absolute() or "\x00" in lines[0]:
        raise ContractError("WS_BAD_CONFIG: bộ phân giải trạm OpcOS phải trả đúng một dòng đường tuyệt đối")
    if result.stderr:
        sys.stderr.write(result.stderr)
    return lines[0]


def opcos_station():
    """Đường OpcOS trả về nếu đã mang dấu trạm, hoặc None khi chưa có trạm."""
    path = opcos_dir()
    return path if path and has_marker(path) else None


def embedded_station(repo):
    """-> (đường, nguồn) của trạm NHÚNG trong `repo`: `<repo>/workspaces`. Chỉ khi nó chưa có mà tên số ít
    cũ `<repo>/workspace` đã là một trạm thì nhận tên cũ (và nhắc đổi tên MỘT lần mỗi tiến trình); có cả
    hai thì ưu tiên `workspaces` và nhắc. Không tạo, không ghi gì ra đĩa."""
    new = os.path.join(repo, WORKSPACE)
    old = os.path.join(repo, LEGACY_WORKSPACE)
    if os.path.isdir(new):
        if has_marker(old):
            _note_once("layout-both", f"[voice-studio] có cả {old} (tên cũ) và {new}; đang dùng {new}. "
                       f"Chuyển dữ liệu cần giữ sang {WORKSPACE}/ rồi xoá {LEGACY_WORKSPACE}/.")
        return new, WORKSPACE
    if has_marker(old):
        _note_once("layout-old", f"[voice-studio] trạm nhúng đang ở tên cũ {old}; nên đổi tên thành {new} "
                   f"(thư mục `{WORKSPACE}`). Vẫn dùng được như cũ, không tự dời.")
        return old, LEGACY_WORKSPACE
    return new, WORKSPACE


UNSET = "unset"
# Câu chung cho mọi thông báo "chưa có trạm" và cho `doctor`: người còn giọng ở nơi khác đừng tưởng mất.
# KHÔNG nêu tên thư mục nào — chỉ chỉ cách trỏ vào nơi họ đang giữ dữ liệu.
OLD_DATA_HINT = "Có dữ liệu cũ ở nơi khác? Dùng `--station <đường>` để trỏ vào đó."
UNSET_HINT = ("WS_STATION_UNSET: chưa xác định được trạm giọng. "
              "Đặt WS_AGENT_VOICE_STUDIO=<thư mục trạm> (thay VOICE_STATION), hoặc truyền "
              "--station, rồi chạy `voice-studio init --station <thư mục trạm>`. " + OLD_DATA_HINT)


def _in_install_cache(path):
    path = Path(path)
    return any(marker in candidate.as_posix().casefold().rstrip("/") + "/"
               for candidate in (path, path.resolve()) for marker in _CACHE_PATHS)


def check_station_target(path):
    from .contract import StationMissing

    if _in_install_cache(path):
        raise StationMissing(UNSET_HINT)
    return path


@contextmanager
def station_override(station):
    """Giữ lựa chọn của lệnh trong phạm vi lần gọi, kể cả khi lệnh lỗi."""
    token = _station_override.set(station)
    try:
        yield
    finally:
        _station_override.reset(token)


def _read_contract(path, label, *, optional=False):
    from .contract import ContractError

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("khoá trùng")
            result[key] = value
        return result

    try:
        data = Path(path).read_text(encoding="utf-8-sig")
        doc = json.loads(data, object_pairs_hook=unique)
        if isinstance(doc, dict):
            return doc
    except FileNotFoundError as exc:
        if optional:
            return {}
        raise ContractError(f"{label}: thiếu {Path(path).name}") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise ContractError(f"{label}: JSON hỏng hoặc có khoá trùng trong {Path(path).name}") from exc
    raise ContractError(f"{label}: {Path(path).name} phải là object JSON")


def _station_manifest():
    from .contract import ContractError

    doc = _read_contract(station_manifest_path(), "WS_BAD_MANIFEST")
    legacy = doc.get("legacy_envs", [])
    if (type(doc.get("version")) is not int or doc["version"] != 2
            or doc.get("repo_key") != STATION_REPO_KEY or doc.get("station_env") != STATION_ENV
            or doc.get("area_id") != "voice" or doc.get("station_kind") != "studio"
            or not isinstance(doc.get("slots"), dict) or not doc["slots"]
            or not isinstance(legacy, list)
            or any(name != "VOICE_STATION" for name in legacy)):
        raise ContractError("WS_BAD_MANIFEST: khai báo trạm giọng v2 không hợp lệ")
    return doc


def _select_station(doc, station, entity):
    from .contract import ContractError

    if station:
        return _expand(station), "--station"
    configured = env(STATION_ENV)
    if configured:
        return _expand(configured), STATION_ENV
    repo = repo_root()
    if entity is not None:
        cfg = _read_contract(Path(repo) / LOCAL_CONFIG, "WS_BAD_CONFIG", optional=True) if repo else {}
        entities = cfg.get("entities")
        path = entities.get(entity) if isinstance(entities, dict) else None
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ContractError(f"WS_ENTITY_UNKNOWN: không có đường tuyệt đối cho pháp nhân {entity!r}")
        return _expand(path), LOCAL_CONFIG
    for name in doc.get("legacy_envs", []):
        value = env(name)
        if value:
            path = _expand(value)
            if not os.path.isdir(path):
                raise ContractError(f"WS_STALE_LEGACY_ENV: {name} trỏ tới thư mục không còn: {path}")
            _note_once(name, f"Đang dùng biến cũ {name}. Chuyển sang {STATION_ENV}.")
            return path, name
    if repo:
        cfg = _read_contract(Path(repo) / LOCAL_CONFIG, "WS_BAD_CONFIG", optional=True)
        sp = cfg.get("station") or cfg.get("station_path") or ""
        if not isinstance(sp, str):
            raise ContractError("WS_BAD_CONFIG: đường trạm trong studio.local.json phải là chuỗi")
        sp = os.path.expanduser(sp.strip())
        if (cfg.get("mode") != "separate" and sp in (WORKSPACE, LEGACY_WORKSPACE)
                and not _in_install_cache(repo)):
            return embedded_station(repo)
        if sp:
            return os.path.abspath(os.path.join(repo, sp)), LOCAL_CONFIG
    path = opcos_dir()
    if path is not None:
        return path, "opcos"
    if repo and Path(repo, ".git").exists() and not _in_install_cache(repo):
        return embedded_station(repo)
    return None, UNSET


def resolve_station(station=None, *, entity=None):
    """Trả (gốc, nguồn) theo bảy bậc của Hợp đồng Trạm v2."""
    path, source = _select_station(_station_manifest(), station or _station_override.get(), entity)
    return (check_station_target(path), source) if path is not None else (None, UNSET)


def station_dir():
    """Gốc trạm giọng theo `resolve_station()`; chưa xác định được ⇒ StationMissing (mã 3)."""
    st = resolve_station()[0]
    if st is None:
        from .contract import StationMissing
        raise StationMissing(UNSET_HINT)
    return st


def station_info(station=None):
    """Nội dung `station.json` của trạm ({} nếu chưa có hoặc hỏng)."""
    return read_json(os.path.join(station or station_dir(), STATION_FILE))[0]


def _engine_from_station(st, info):
    rel = os.path.expanduser(str(info.get("engine_dir") or "omnivoice"))
    return rel if os.path.isabs(rel) else os.path.join(st, *rel.replace("\\", "/").split("/"))


def _engine_override(station_source, *, entity=None):
    from .contract import ContractError

    if entity is not None or station_source in ("--station", STATION_ENV, "VOICE_STATION"):
        return None
    value = env(ENGINE_ENV)
    if not value:
        return None
    path = _expand(value)
    if not os.path.isdir(path):
        raise ContractError(f"{STALE_ENGINE_ENV}: {ENGINE_ENV} trỏ tới thư mục không tồn tại: {path}. "
                            f"{STALE_ENGINE_HINT}")
    return path


def engine_dir(*, entity=None):
    """Thư mục engine (venv + voices): OMNIVOICE_DIR khi trạm đến từ bậc tự tìm;
    nếu đã chỉ rõ trạm thì dùng `station.json: engine_dir` → <trạm>/omnivoice."""
    from .contract import StationMissing

    st, source = resolve_station(entity=entity)
    override = _engine_override(source, entity=entity)
    if override is not None:
        return override
    if st is None:
        raise StationMissing(UNSET_HINT)
    return _engine_from_station(st, station_info(st))


# ── runtime/ của OpcOS (hợp đồng runtime-resource-v1 + runtime-layout-v2) ──────────────────────

RUNTIME_REPO_KEY = "agent-voice-studio"
RUNTIME_CATEGORIES = ("mcp", "engines", "tools", "venvs", "scripts", "bin", "maintenance", "state",
                      "logs", "cache", "backups", "_archive")
NEEDS_FILE = "opcos-runtime.json"
RESOURCE_MANIFEST = ".opcos-resource.json"
# slugPattern + windowsReservedPattern + slugMaxLength của runtime-layout-v2.json
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.IGNORECASE)
_SLUG_MAX = 64
# Ngân sách đường dài (`dir_rel`, `file_rel`) khi venv engine KHÔNG cài theo khoá: `pip install torch` không ghim
# kéo torch >= 2.13, thư mục giấy phép lồng sâu ~160 ký tự (phép đo PV-T22: gốc > ~88 ký tự là gãy WinError 206)
# ⇒ dùng số đo PLAN TK5 cho venv torch 2.13 (sep/cv): 186/197. Số 109/150 của `opcos-runtime.json` chỉ đúng với
# torch 2.12 mà khoá `locks/omnivoice-windows.txt` ghim, tức venv do `opcos-runtime` dựng (có tệp khai sinh).
DEFAULT_PATH_BUDGET = (186, 197)
# Số khai `paths` của venvs/omnivoice trong `opcos-runtime.json` (torch 2.12 theo khoá). Dùng cho venv có tệp khai
# sinh khi không đọc được tệp nhu cầu — `ensure` cài gói dạng bản sao nên `repo_root()` thường là None (RF4).
LOCKED_ENGINE_BUDGET = (109, 150)


def _bad_key(what, value, why):
    return ValueError(f"RT_BAD_KEY {what} {value!r}: {why}")


def _check_slug(what, value):
    if (not isinstance(value, str) or not _SLUG.match(value) or len(value) > _SLUG_MAX
            or _WIN_RESERVED.match(value)):
        raise _bad_key(what, value, f"phải khớp {_SLUG.pattern}, dài ≤ {_SLUG_MAX}, "
                                    "không phải tên dành riêng của Windows")


def runtime_root(env=None, home=None, isfile=None):
    """Gốc runtime R theo hợp đồng, hoặc None khi máy không có OpcOS (`RT_NO_OPCOS` — không phải lỗi).

        $OPCOS_RUNTIME → $OPCOS_ROOT/runtime → (`<home>/OpcOS/paths.json` có ⇒ `<home>/OpcOS/runtime`) → None

    `env` (dict, mặc định `os.environ`), `home` (mặc định thư mục cá nhân) và `isfile` (mặc định
    `os.path.isfile`) chỉ để test thuần. Biến rỗng/khoảng trắng coi như chưa đặt. Không tạo gì.
    """
    environ = os.environ if env is None else env

    def get(name):
        return (environ.get(name) or "").strip()

    if get("OPCOS_RUNTIME"):
        return Path(get("OPCOS_RUNTIME"))
    if get("OPCOS_ROOT"):
        return Path(get("OPCOS_ROOT")) / "runtime"
    base = Path(home if home is not None else os.path.expanduser("~")) / "OpcOS"
    if (isfile or os.path.isfile)(base / "paths.json"):
        return base / "runtime"
    return None


def _resource_path(category, repo_key, resource_key, env=None, home=None, isfile=None):
    """`R/<category>/<repoKey>/<resourceKey>` hoặc None (không có R). Khoá sai ⇒ ValueError("RT_BAD_KEY …")
    — kiểm TRƯỚC khi tìm R, để khoá sai báo lỗi cả trên máy không có OpcOS."""
    if category not in RUNTIME_CATEGORIES:
        raise _bad_key("category", category, "không thuộc 12 category của runtime-layout-v2")
    _check_slug("repoKey", repo_key)
    if repo_key == "shared":
        raise _bad_key("repoKey", repo_key, "`shared` dành riêng cho tài nguyên dùng chung")
    _check_slug("resourceKey", resource_key)
    root = runtime_root(env=env, home=home, isfile=isfile)
    return None if root is None else root / category / repo_key / resource_key


def runtime_resource(category, resource_key, env=None, home=None, isfile=None):
    """Đích tài nguyên RIÊNG của repo này: `R/<category>/agent-voice-studio/<resource_key>`; None nếu máy
    không có OpcOS (dùng đích cũ). Không kiểm tồn tại — chỗ gọi tự `is_dir()`."""
    return _resource_path(category, RUNTIME_REPO_KEY, resource_key, env=env, home=home, isfile=isfile)


def opcos_runtime_cli(windows=None, env=None, home=None, isfile=None):
    """Lệnh gọi CLI `opcos-runtime` (dạng argv, chưa kèm lệnh con), hoặc None khi không có R hay không
    có tệp vỏ — nghĩa là chưa cài công cụ, KHÔNG phải lỗi.

    Tệp vỏ ở `<R>/../system/operations/runtime/opcos-runtime.ps1` (Windows, chạy qua PowerShell) hoặc `.sh`.
    """
    root = runtime_root(env=env, home=home, isfile=isfile)
    if root is None:
        return None
    windows = (os.name == "nt") if windows is None else windows
    name = "opcos-runtime.ps1" if windows else "opcos-runtime.sh"
    script = root.parent / "system" / "operations" / "runtime" / name
    if not (isfile or os.path.isfile)(script):
        return None
    return ["powershell", "-NoProfile", "-File", str(script)] if windows else ["bash", str(script)]


def venv_path_budget(key="omnivoice", repo=None, default=DEFAULT_PATH_BUDGET):
    """(`dir_rel`, `file_rel`) của venv `key` khai trong `<repo>/opcos-runtime.json`; không khai/không có tệp
    thì `DEFAULT_PATH_BUDGET` (186/197). Dùng cho phép kiểm đường dài của `doctor` (FR3.8)."""
    repo = repo or repo_root()
    doc = read_json(os.path.join(repo, NEEDS_FILE))[0] if repo else {}
    for n in doc.get("needs") or []:
        if isinstance(n, dict) and n.get("category") == "venvs" and n.get("key") == key:
            p = n.get("paths") or {}
            if isinstance(p.get("dir_rel"), int) and isinstance(p.get("file_rel"), int):
                return p["dir_rel"], p["file_rel"]
    return default


def engine_path_budget(venv, repo=None):
    """Ngân sách đường dài của venv engine `venv`: có `.opcos-resource.json` (cài theo khoá, torch ghim) ⇒ số
    khai trong `opcos-runtime.json` (không đọc được tệp đó — gói cài dạng bản sao — thì `LOCKED_ENGINE_BUDGET`,
    109/150); không có (venv tự dựng, torch không ghim) ⇒ 186/197 — xem
    `DEFAULT_PATH_BUDGET`."""
    if venv and (Path(venv) / RESOURCE_MANIFEST).is_file():
        return venv_path_budget("omnivoice", repo, default=LOCKED_ENGINE_BUDGET)
    return DEFAULT_PATH_BUDGET


def engine_venv(st=None):
    """Venv engine thật đang dùng (Path). Thứ tự:

        `station.json: venv` tuyệt đối VÀ tồn tại → `R/venvs/agent-voice-studio/omnivoice` nếu tồn tại
        → `<engine_dir>/.venv`

    `venv` tương đối trong station.json (giá trị mẫu `omnivoice/.venv`) không tính: nó chỉ ghi lại đích
    cũ. `st` = gốc trạm (mặc định trạm đang phân giải); engine dir của `st` lấy từ station.json của nó.
    """
    info = station_info(st) if st else station_info()
    mine = os.path.expanduser(str(info.get("venv") or "").strip())
    if mine and os.path.isabs(mine) and os.path.isdir(mine):
        return Path(mine)
    rt = runtime_resource("venvs", "omnivoice")
    if rt is not None and rt.is_dir():
        return rt
    if st:
        return Path(_engine_from_station(st, info)) / ".venv"
    return Path(engine_dir()) / ".venv"


def voices_dir():
    """Kho PHẲNG kiểu cũ: VOICES_DIR → <engine>/voices. Trạm kiểu mới đọc `profiles/<tên>/voice/` trước
    (xem `profiles_dir()`); kho phẳng chỉ còn là chỗ lùi cho trạm chưa dời."""
    v = env("VOICES_DIR")
    return _expand(v) if v else os.path.join(engine_dir(), "voices")


def _slot_entry(entry, label):
    from .contract import ContractError

    if isinstance(entry, str):
        path, legacy = entry, None
    elif isinstance(entry, dict) and entry.keys() <= {"path", "legacy_env"}:
        path, legacy = entry.get("path"), entry.get("legacy_env")
    else:
        path, legacy = None, None
    if not isinstance(path, str) or (legacy is not None and (
            not isinstance(legacy, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", legacy))):
        raise ContractError(f"{label}: cấu hình slot không hợp lệ")
    if ".." in path.split("/"):
        raise ContractError(f"WS_SLOT_OUTSIDE_STATION: đường của slot chứa '..': {path}")
    if (any(c in path for c in '\\:<>|?*"\x00\r\n')
            or not all(part and not part.endswith((" ", ".")) for part in path.split("/"))):
        raise ContractError(f"{label}: đường của slot phải là đường tương đối dùng dấu /")
    return path, legacy


def _slot_target(station, path, *, override=False):
    from .contract import ContractError

    base = Path(station).resolve() if station else None
    candidate = Path(os.path.expanduser(path.replace("\\", "/")))
    try:
        target = (base / candidate if base else candidate).resolve()
        if not override and (".." in candidate.parts or not target.is_relative_to(base)):
            raise ContractError(f"WS_SLOT_OUTSIDE_STATION: đích slot nằm ngoài trạm: {target}")
        for checked in (candidate, target):
            if {"_confidential", "_private", "_transfer"}.intersection(part.casefold() for part in checked.parts):
                raise ContractError(f"WS_SLOT_FORBIDDEN: đích slot thuộc vùng cấm: {target}")
    except (OSError, RuntimeError, ValueError) as exc:
        raise ContractError("WS_BAD_CONFIG: không kiểm được đường đích slot") from exc
    return check_station_target(str(target))


def _resolve_slot(key, *, legacy_key=None, music_root=False):
    from .contract import ContractError, StationMissing

    station = resolve_station()[0]
    doc = _station_manifest()
    info = _read_contract(Path(station) / STATION_FILE, "WS_BAD_STATION_JSON", optional=True) if station else {}
    slots = info.get("slots", {})
    if not isinstance(slots, dict):
        raise ContractError("WS_BAD_STATION_JSON: slots phải là object")
    entries = []
    for source, label in ((slots, "WS_BAD_STATION_JSON"), (doc["slots"], "WS_BAD_MANIFEST")):
        if key in source:
            entries.append(_slot_entry(source[key], label))
    if not entries:
        raise StationMissing(f"WS_SLOT_MISSING: chưa khai slot {key}")

    override = env(f"{STATION_ENV}__SLOT_{key.upper()}")
    if not override:
        for _, legacy in entries:
            if legacy and (override := env(legacy)):
                _note_once("slot:" + legacy, f"Đang dùng biến cũ {legacy}. "
                           f"Chuyển sang {STATION_ENV}__SLOT_{key.upper()}.")
                break
    if override:
        target = _slot_target(station, _expand(override), override=True)
    elif station is None:
        raise StationMissing(UNSET_HINT)
    elif key not in slots and legacy_key and info.get(legacy_key):
        if not isinstance(info[legacy_key], str):
            raise ContractError(f"WS_BAD_STATION_JSON: {legacy_key} phải là chuỗi")
        return _slot_target(station, info[legacy_key])
    elif (key == "music" and not music_root and key not in slots
          and not Path(station, MUSIC_DIRNAME).is_dir() and Path(station, "assets", "bgm").is_dir()):
        target = _slot_target(station, "assets/bgm")
    else:
        target = _slot_target(station, entries[0][0])
    return os.path.dirname(target) if music_root else target


def resolve_slot(key):
    """Đọc một ô dữ liệu đã có. Các hàm tính đích ghi dùng đường trước khi tạo thư mục."""
    from .contract import StationMissing

    accessors = {"music": bgm_dir, "out": work_dir, "profiles": profiles_dir}
    target = accessors[key]() if key in accessors else _resolve_slot(key)
    if not os.path.isdir(target):
        raise StationMissing(f"WS_SLOT_MISSING: chưa có thư mục {target}")
    return target


def profiles_dir():
    """Đích ô profiles, kể cả trước khi tạo cây profile."""
    return _resolve_slot("profiles", legacy_key="profiles_dir")


def music_dir():
    """Gốc nhạc là thư mục cha của ô thư viện hoặc khoá `music_dir` của trạm cũ."""
    return _resolve_slot("music", legacy_key="music_dir", music_root=True)


def has_new_layout():
    """Trạm đang dùng đã có thư mục `profiles/` (kiểu mới) chưa? Chưa xác định được trạm ⇒ False."""
    try:
        return os.path.isdir(profiles_dir())
    except Exception:       # noqa: BLE001 — StationMissing: không có trạm thì không có kiểu mới
        return False


def nfc(s):
    return unicodedata.normalize("NFC", s) if s else s


def is_profile_folder(name):
    """Tên thư mục dưới `profiles/` có được tính là MỘT profile không? Bỏ `_x`, `.x` và `archive`."""
    return bool(name) and not name.startswith(("_", ".")) and nfc(name).casefold() != ARCHIVE_DIRNAME


def profile_folder(name, root=None):
    """Tên thư mục THẬT trên đĩa của profile `name` dưới `profiles/` (so theo NFC — macOS lưu NFD), hoặc
    None nếu chưa có thư mục đó. `root` mặc định `profiles_dir()`."""
    root = root or profiles_dir()
    if not name or not is_profile_folder(name):
        return None
    # Đối chiếu danh sách trước: APFS coi NFC/NFD là một nên `isdir` không cho biết tên thật.
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        entries = []
    if name in entries and os.path.isdir(os.path.join(root, name)):
        return name
    key = nfc(name)
    for n in entries:
        if is_profile_folder(n) and nfc(n) == key and os.path.isdir(os.path.join(root, n)):
            return n
    return name if os.path.isdir(os.path.join(root, name)) else None      # đĩa không phân biệt hoa/thường


def profile_root(name):
    """`profiles/<tên>/` của `name` (thư mục có sẵn khớp theo NFC, không có thì chính `name`). Tên không
    được là đường dẫn, `..`, rỗng, hay tên dành riêng (`_x`, `.x`, `archive`) — ContractError."""
    bad_chars = "/\\:"
    if (not name or name in (".", "..") or any(c in name for c in bad_chars)
            or not is_profile_folder(name)):
        from .contract import ContractError
        raise ContractError(f"tên profile không hợp lệ cho cây profiles/: {name!r} "
                            "(không có / \\ :, không bắt đầu bằng _ hoặc ., không phải 'archive')")
    root = profiles_dir()
    return os.path.join(root, profile_folder(name, root) or name)


def bgm_dir():
    """Đích ô music. VOICE_BGM_DIR nhận cả tên cũ NEWS_BGM_DIR; trạm cũ còn đọc assets/bgm."""
    return _resolve_slot("music", legacy_key="bgm_dir")


def work_dir():
    """Đích ô out cho thư mục làm việc và đầu ra tạm."""
    return _resolve_slot("out", legacy_key="work_dir")


def lab_dir(*parts):
    """Chỗ làm việc của bộ công cụ dựng giọng (đào clip, dựng profile): `lab_dir(<tên profile>, …)`.

    Trạm kiểu mới: `profiles/<tên>/lab/…`. Nếu `<work>/lab/<tên>` kiểu cũ còn mà `profiles/<tên>/lab` chưa có
    thì dùng tiếp chỗ cũ (một dòng cảnh báo — dời bằng `voice-studio station migrate-layout`). Trạm cũ chưa có
    `profiles/`: `<work>/lab/<tên>/…` như trước. Không có tên (gọi trần) ⇒ gốc `<work>/lab`.
    """
    if not parts:
        return os.path.join(work_dir(), "lab")
    name, rest = parts[0], parts[1:]
    legacy = os.path.join(work_dir(), "lab", name)
    if has_new_layout():
        new = os.path.join(profile_root(name), "lab")
        if os.path.isdir(new) or not os.path.isdir(legacy):
            return os.path.join(new, *rest)
        _note_once(f"lab-legacy:{name}",
                   f"[voice-studio] đang dùng chỗ làm việc kiểu cũ {legacy}; dời vào profiles/<tên>/lab "
                   "bằng `voice-studio station migrate-layout`.")
        return os.path.join(legacy, *rest)
    return os.path.join(legacy, *rest)


def _tool(name):
    d = env("FFMPEG_DIR")
    if d:
        found = shutil.which(name, path=_expand(d))
        if found:
            return found
    return shutil.which(name)


def ffmpeg_exe():
    """ffmpeg: FFMPEG_DIR → PATH → bản đóng gói của imageio-ffmpeg (nếu có) → lỗi kèm hướng dẫn."""
    found = _tool("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    raise RuntimeError(
        "Không tìm thấy ffmpeg. Cài ffmpeg (Windows: winget install Gyan.FFmpeg; "
        "macOS: brew install ffmpeg) hoặc đặt FFMPEG_DIR trỏ tới thư mục chứa nó.")


def ffprobe_exe():
    """ffprobe nếu có (không bắt buộc — thiếu thì đo thời lượng bằng ffmpeg)."""
    return _tool("ffprobe")
