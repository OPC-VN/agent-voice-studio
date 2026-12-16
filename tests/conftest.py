"""Cấu hình chung cho test của package `voice_studio`.

Mọi test ở đây chạy KHÔNG cần model, KHÔNG cần GPU, KHÔNG cần torch: phần nặng được
thay bằng module giả. Hai việc làm chung cho mọi test:

1. Đưa gốc repo vào `sys.path` để `import voice_studio` chạy được cả khi chưa cài package.
2. Xoá sạch các biến môi trường hợp đồng trước MỖI test — máy của người chạy test có thể
   đang đặt `VOICE_STATION`, `OMNIVOICE_DIR`, `NEWS_BGM`… và test không được phép đọc
   nhầm trạm thật của máy đó.
"""
import json
import os
import sys
from contextlib import contextmanager

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

CONTRACT_VARS = (
    "WS_AGENT_VOICE_STUDIO",
    "VOICE_STATION", "OMNIVOICE_DIR", "VOICES_DIR", "VOICE_DEFAULT_PROFILE",
    "OMNIVOICE_DEVICE", "OMNIVOICE_ONLINE", "OMNIVOICE_MODEL", "OMNIVOICE_TARGET_RMS_DB",
    "VOICE_BGM", "VOICE_BGM_VOL", "VOICE_BGM_DIR",
    "NEWS_BGM", "NEWS_BGM_VOL", "NEWS_BGM_DIR",
    "FFMPEG_DIR", "VOICE_STUDIO_WORK", "VOICE_CLEAN_DIR", "HF_HOME", "HF_HUB_CACHE",
    "STUDIO_PORT", "VOICE_STUDIO_REPO",
    "OPCOS_WORKSPACES", "OPCOS_ROOT", "OPCOS_RUNTIME", "VOICE_CLEAN_MODELS",
)


@pytest.fixture(autouse=True)
def _clean_contract_env(monkeypatch, tmp_path):
    for name in CONTRACT_VARS:
        monkeypatch.delenv(name, raising=False)
    for name in tuple(os.environ):
        if name.startswith("WS_AGENT_VOICE_STUDIO__SLOT_"):
            monkeypatch.delenv(name)
    # Thư mục cá nhân của máy chạy test không được lọt vào kết quả phân giải.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    # Bản clone đang chạy test có thể có workspaces/ hoặc studio.local.json thật (chế độ
    # embedded của người phát triển) — trỏ "repo" sang một thư mục tạm rỗng.
    monkeypatch.setenv("VOICE_STUDIO_REPO", str(tmp_path / "no-repo"))
    # Cảnh báo tên biến cũ phát MỘT lần/tiến trình; mỗi test phải là một tờ giấy trắng,
    # nếu không test chạy sau sẽ không thấy cảnh báo mà test chạy trước đã "tiêu" mất.
    from voice_studio import _env
    _env.reset_deprecation_warnings()
    yield


@pytest.fixture
def sandbox_home(tmp_path, monkeypatch):
    """HOME giả không junction. Biến trạm và `OPCOS_*` đã bị
    `_clean_contract_env` (autouse) xoá — fixture này KHÔNG tự xoá lại.

    Đặt đủ bốn biến home (`expanduser` trên Windows đọc USERPROFILE, PowerShell con tính lại từ
    HOMEDRIVE/HOMEPATH) để không có đường nào dẫn về home thật của máy chạy test.
    """
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    # Biến trạm và OPCOS_* đã bị `_clean_contract_env` (autouse) xoá; KHÔNG xoá lại ở đây vì
    # VOICE_STUDIO_REPO do fixture `repo` của từng file đặt có thể đã chạy trước.
    drive, tail = os.path.splitdrive(str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", drive)
    monkeypatch.setenv("HOMEPATH", tail)
    return home


STATION_REL = "_STUDIOS/agent-voice-studio"


@pytest.fixture
def fake_ws_resolver(tmp_path):
    """Resolver và bản đồ giả; bên gọi tự chọn biến định vị gốc OpcOS."""
    def install(root=tmp_path, destination=STATION_REL):
        script = root / "system" / "operations" / "lib" / "ws_resolve.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(
            '''import json
import os
import sys
from pathlib import Path

command, repo_key, flag, manifest = sys.argv[1:]
assert command == "station" and repo_key == "agent-voice-studio" and flag == "--manifest"
map_data = json.loads(Path(__file__).with_name("fake-map.json").read_text(encoding="utf-8"))
area = map_data[repo_key]
try:
    declaration = json.loads(Path(manifest).read_text(encoding="utf-8-sig"))
    expected = {"version": 2, "repo_key": repo_key, "station_env": "WS_AGENT_VOICE_STUDIO",
                "area_id": area["area_id"]}
    if any(declaration.get(key) != value for key, value in expected.items()) or type(declaration["version"]) is not int:
        raise ValueError("unexpected station declaration")
except (OSError, ValueError) as error:
    print(f"WS_BAD_MANIFEST: {error}", file=sys.stderr)
    sys.exit(2)

base = os.environ.get("OPCOS_WORKSPACES", "").strip()
if not base:
    base = Path(__file__).parents[3] / "workspaces"
print(Path(base).expanduser().absolute() / area["destination"])
''',
            encoding="utf-8",
        )
        map_file = script.with_name("fake-map.json")
        map_file.write_text(json.dumps({"agent-voice-studio": {
            "area_id": "voice", "destination": str(destination),
        }}), encoding="utf-8")
        return map_file

    return install


@pytest.fixture
def default_ws_resolver(fake_ws_resolver):
    fake_ws_resolver()


# ── Engine GIẢ dùng chung cho test CLI / MCP / make-profile ─────────────────────────────
# torch + omnivoice giả đặt vào sys.modules; model giả sinh sóng sin ngắn, ghi lại mọi lần gọi.

import types  # noqa: E402

SR = 24000


class FakePrompt:
    def __init__(self, ref_audio=None, ref_text=None):
        self.ref_audio, self.ref_text = ref_audio, ref_text

    def save(self, path):
        with open(path, "wb") as f:
            f.write(b"fake-prompt")


class FakeModel:
    sampling_rate = SR

    def __init__(self):
        self.calls = []
        self.grad_calls = []
        self.fail = False
        self.asr_text = ""

    def generate(self, **kw):
        import numpy as np
        import torch
        self.grad_calls.append(("generate", torch.is_grad_enabled()))
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("CUDA out of memory (giả)")
        n = max(1, len(kw.get("text", ""))) * 240
        t = np.arange(n, dtype="float32") / SR
        return [0.2 * np.sin(2 * np.pi * 220 * t).astype("float32")]

    def create_voice_clone_prompt(self, ref_audio=None, ref_text=None):
        import torch
        self.grad_calls.append(("create_voice_clone_prompt", torch.is_grad_enabled()))
        return FakePrompt(ref_audio, ref_text)

    def load_asr_model(self):
        pass

    def _asr_pipe(self, data, **kw):
        return {"text": self.asr_text}


def _fake_torch():
    t = types.ModuleType("torch")
    grad_enabled = True

    @contextmanager
    def no_grad():
        nonlocal grad_enabled
        previous = grad_enabled
        grad_enabled = False
        try:
            yield
        finally:
            grad_enabled = previous

    t.no_grad = t.inference_mode = no_grad
    t.is_grad_enabled = lambda: grad_enabled
    t.float16, t.float32 = "fp16", "fp32"
    t.manual_seed = lambda s: None
    t.cuda = types.SimpleNamespace(is_available=lambda: False, manual_seed_all=lambda s: None,
                                   get_device_name=lambda i: "none")
    t.mps = types.SimpleNamespace(manual_seed=lambda s: None)
    t.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    return t


@pytest.fixture
def fake_engine(monkeypatch):
    """Cài torch + omnivoice giả; trả model giả mà `engine.load()` sẽ trả về."""
    from voice_studio import engine, profiles
    model = FakeModel()
    ov = types.ModuleType("omnivoice")

    class OmniVoice:
        @classmethod
        def from_pretrained(cls, *a, **k):
            return model
    ov.OmniVoice = OmniVoice
    monkeypatch.setitem(sys.modules, "torch", _fake_torch())
    monkeypatch.setitem(sys.modules, "omnivoice", ov)
    engine.unload()
    profiles.clear_cache()
    yield model
    engine.unload()
    profiles.clear_cache()


def write_wav(path, seconds=1.0, amp=0.2):
    import numpy as np
    import soundfile as sf
    t = np.arange(int(SR * seconds), dtype="float32") / SR
    sf.write(str(path), (amp * np.sin(2 * np.pi * 180 * t)).astype("float32"), SR)
    return str(path)


@pytest.fixture
def station(tmp_path, monkeypatch):
    """Trạm giọng tạm: <st>/omnivoice/voices/ có 2 profile trung tính, chưa chọn mặc định."""
    st = tmp_path / "station"
    voices = st / "omnivoice" / "voices"
    voices.mkdir(parents=True)
    for name in ("demo", "other"):
        write_wav(voices / f"{name}.wav")
        (voices / f"{name}.txt").write_text("Đây là lời mẫu trung tính.", encoding="utf-8")
    monkeypatch.setenv("VOICE_STATION", str(st))
    from voice_studio import profiles
    profiles.set_voices_dir(None)
    profiles.clear_cache()
    return st


def last_json(text):
    """Dòng JSON cuối (không rỗng) của stdout — đúng cách bên gọi đọc hợp đồng."""
    import json
    lines = [ln for ln in text.splitlines() if ln.strip()]
    assert lines, "stdout rỗng — hợp đồng đòi một dòng JSON cuối"
    return json.loads(lines[-1])
