#!/usr/bin/env python3
"""Phân giải gốc và ô dữ liệu của repo từ tệp khai trạm."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
MANIFEST = REPO / "workspace.station.json"
ROOT_ENV = "OPCOS_ROOT"
WORKSPACES_ENV = "OPCOS_WORKSPACES"
KEY = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SLOT_KEY = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
CACHES = ("/.gemini/config/plugins/", "/.claude/plugins/cache/",
          "/.codex/plugins/", "/site-packages/")
FORBIDDEN = {"_confidential", "_private", "_transfer"}


class StationError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class DelegatedError(StationError):
    """Giữ nguyên thông điệp của bộ phân giải dùng chung."""


class StationParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"WS_BAD_INPUT: {message}\n")


def _bad(label, message):
    raise StationError(2, f"{label}: {message}")


def _unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"khoá trùng {key!r}")
        obj[key] = value
    return obj


def _read_object(path, label, optional=False):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
    except FileNotFoundError:
        if optional:
            return {}
        _bad(label, f"thiếu {path.name}")
    except (OSError, ValueError, RecursionError):
        _bad(label, f"không đọc được JSON hợp lệ từ {path.name}")
    if not isinstance(data, dict):
        _bad(label, f"{path.name} phải chứa object JSON")
    return data


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _relative(value):
    return (
        isinstance(value, str)
        and not any(char in value for char in '\\:<>|?*"\x00\r\n')
        and all(part and not part.endswith((" ", ".")) for part in value.split("/"))
    )


def _slot_path(entry):
    return entry["path"] if isinstance(entry, dict) else entry


def _validate_slots(slots, label):
    if not isinstance(slots, dict):
        _bad(label, "slots phải là object")
    for key, entry in slots.items():
        if not _matches(SLOT_KEY, key):
            _bad(label, f"khoá slot sai mẫu: {key!r}")
        if isinstance(entry, dict) and (
            "path" not in entry or entry.keys() - {"path", "legacy_env"}
            or ("legacy_env" in entry and not _matches(ENV_KEY, entry["legacy_env"]))
        ):
            _bad(label, f"cấu hình slot không hợp lệ: {key}")
        path = _slot_path(entry)
        if not _relative(path):
            if label == "WS_BAD_STATION_JSON" and isinstance(path, str) and ".." in path.split("/"):
                _bad("WS_SLOT_OUTSIDE_STATION", f"đường của slot {key} chứa '..'")
            _bad(label, f"đường của slot {key} phải là đường tương đối dùng dấu /")


def _manifest():
    label = "WS_BAD_MANIFEST"
    doc = _read_object(MANIFEST, label)
    required = {"version", "repo_key", "station_env", "area_id"}
    version = doc.get("version")
    if type(version) is not int or version not in (1, 2):
        _bad(label, "version phải là số nguyên 1 hoặc 2")
    optional = set()
    if version == 2:
        required |= {"station_kind", "slots"}
        optional = {"clients", "standalone_dir", "legacy_envs", "standalone_scaffold"}
    if required - doc.keys() or doc.keys() - required - optional:
        _bad(label, "thiếu khoá bắt buộc hoặc có khoá lạ")
    repo_key = doc["repo_key"]
    if not _matches(KEY, repo_key):
        _bad(label, "repo_key sai mẫu")
    if doc["station_env"] != "WS_" + repo_key.upper().replace("-", "_"):
        _bad(label, "station_env không khớp repo_key")
    if not _matches(r"[a-z0-9][a-z0-9_-]*", doc["area_id"]):
        _bad(label, "area_id sai mẫu")
    if version == 2:
        if doc["station_kind"] not in ("studio", "department", "guest", "system"):
            _bad(label, "station_kind không hợp lệ")
        if type(doc.get("clients", False)) is not bool:
            _bad(label, "clients phải là bool")
        directory = doc.get("standalone_dir", "workspaces")
        if not _relative(directory) or "/" in directory:
            _bad(label, "standalone_dir phải là đường tương đối một cấp")
        for key, valid in (("legacy_envs", lambda value: _matches(ENV_KEY, value)),
                           ("standalone_scaffold", _relative)):
            values = doc.get(key, [])
            if not isinstance(values, list) or not all(valid(value) for value in values):
                _bad(label, f"{key} phải là danh sách hợp lệ")
        _validate_slots(doc["slots"], label)
        if not doc["slots"]:
            _bad(label, "slots không được rỗng")
    return doc


def _absolute(value, source):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str):
        value = value.strip()
    if not isinstance(value, (str, os.PathLike)) or any(c in os.fspath(value) for c in "\x00\r\n"):
        _bad("WS_BAD_CONFIG", f"{source} phải là đường tuyệt đối")
    path = Path(value)
    if not path.is_absolute():
        _bad("WS_BAD_CONFIG", f"{source} phải là đường tuyệt đối")
    return path


def _env_dir(name):
    return _absolute(os.environ.get(name), name)


def _guard_cache(doc, path):
    for candidate in (path, path.resolve()):
        norm = os.path.normcase(candidate.as_posix()).replace("\\", "/").casefold()
        if any(segment in norm.rstrip("/") + "/" for segment in CACHES):
            raise StationError(3, f"WS_STATION_UNSET: đường nằm trong bộ nhớ đệm cài đặt: {path}. "
                               f"Đặt {doc['station_env']} hoặc --station tới thư mục dữ liệu.")


def _shared_resolver():
    root = _env_dir(ROOT_ENV)
    if root is None:
        workspaces = _env_dir(WORKSPACES_ENV)
        if workspaces is None:
            return None
        root = workspaces.parent
    resolver = root / "system/operations/lib/ws_resolve.py"
    if not resolver.is_file():
        _bad("WS_BAD_CONFIG", f"không tìm thấy bộ phân giải: {resolver}")
    return resolver


def _shared_call(resolver, doc, command, *args):
    env = os.environ.copy()
    for name in (doc["station_env"], *doc.get("legacy_envs", [])):
        env.pop(name, None)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [sys.executable, str(resolver), command, doc["repo_key"], *args,
             "--manifest", str(MANIFEST)],
            env=env, capture_output=True, encoding="utf-8", timeout=30,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as error:
        _bad("WS_BAD_CONFIG", f"không nhận được kết quả từ bộ phân giải: {error}")
    if result.returncode:
        raise DelegatedError(result.returncode, result.stderr)
    lines = result.stdout.splitlines()
    if len(lines) != 1 or not Path(lines[0]).is_absolute() or "\x00" in lines[0]:
        _bad("WS_BAD_CONFIG", "bộ phân giải phải trả đúng một đường tuyệt đối")
    sys.stderr.write(result.stderr)
    return Path(lines[0])


def _local_config():
    return _read_object(REPO / "studio.local.json", "WS_BAD_CONFIG", optional=True)


def _select_root(doc, station, entity):
    for path, source in ((station, "--station"), (os.environ.get(doc["station_env"]), doc["station_env"])):
        found = _absolute(path, source)
        if found is not None:
            return found, None
    if entity:
        entities = _local_config().get("entities", {})
        path = _absolute(entities.get(entity), f"entities[{entity!r}]") if isinstance(entities, dict) else None
        if path is None:
            _bad("WS_ENTITY_UNKNOWN", f"không có pháp nhân {entity!r}")
        return path, None
    for name in doc.get("legacy_envs", []):
        path = _env_dir(name)
        if path is None:
            continue
        warning = f"Đang dùng biến cũ {name}. Chuyển sang {doc['station_env']}."
        if not path.exists():
            try:
                resolver = _shared_resolver()
                replacement = resolver is not None and _shared_call(resolver, doc, "station").is_dir()
            except StationError as error:
                replacement = False
                warning = f"Cảnh báo bậc 6 (mã {error.code}). {warning}"
            if replacement:
                _bad("WS_STALE_LEGACY_ENV", f"{name} trỏ tới đường không còn: {path}")
        print(warning, file=sys.stderr)
        return path, None
    local = _absolute(_local_config().get("station"), "studio.local.json#station")
    if local is not None:
        return local, None
    resolver = _shared_resolver()
    if resolver is not None:
        return _shared_call(resolver, doc, "station"), resolver
    if (REPO / ".git").exists():
        return REPO / doc.get("standalone_dir", "workspaces"), None
    raise StationError(3, f"WS_STATION_UNSET: đặt {doc['station_env']} hoặc --station tới thư mục dữ liệu.")


def _root(doc, station, entity=None):
    base, resolver = _select_root(doc, station, entity)
    _guard_cache(doc, base)
    return base, resolver


def resolve_root(station=None, entity=None):
    return _root(_manifest(), station, entity)[0]


def _check_slot_target(path, base=None):
    real = path.resolve()
    if any(part.casefold() in FORBIDDEN for candidate in (path, real) for part in candidate.parts):
        _bad("WS_SLOT_FORBIDDEN", f"đích slot thuộc vùng cấm: {path}")
    if base is not None and not real.is_relative_to(base.resolve()):
        _bad("WS_SLOT_OUTSIDE_STATION", f"đích slot nằm ngoài trạm: {path}")


def _slot_override(doc, key, entries):
    override = _env_dir(f"{doc['station_env']}__SLOT_{key.upper()}")
    if override is not None:
        return override
    for entry in entries:
        if isinstance(entry, dict) and "legacy_env" in entry:
            path = _env_dir(entry["legacy_env"])
            if path is not None:
                return path
    return None


def resolve_slot(key, *, client=None, ensure=False, station=None, entity=None):
    doc = _manifest()
    if not _matches(SLOT_KEY, key) or (client is not None and not _matches(KEY, client)):
        _bad("WS_BAD_INPUT", "khoá slot hoặc tên khách sai mẫu")
    if doc["version"] == 1:
        _bad("WS_SLOT_UNDECLARED", f"tệp khai trạm v1 không khai slot {key}")
    base, resolver = _root(doc, station, entity)
    if resolver is not None:
        args = [key, "--path-only"]
        if client is not None:
            args.extend(("--client", client))
        target = _shared_call(resolver, doc, "slot", *args)
    else:
        local = _read_object(base / "station.json", "WS_BAD_STATION_JSON", optional=True).get("slots", {})
        _validate_slots(local, "WS_BAD_STATION_JSON")
        entries = (local.get(key), doc["slots"].get(key))
        entry = next((value for value in entries if value is not None), None)
        if entry is None:
            _bad("WS_SLOT_UNDECLARED", f"chưa khai slot {key}")
        if client is not None and (not doc.get("clients") or doc["station_kind"] == "guest"):
            raise StationError(3, "WS_NO_CLIENTS: trạm không nhận khách")
        override = _slot_override(doc, key, entries) if client is None else None
        parent = base if client is None else base / "_PROJECTS" / client
        target = override if override is not None else parent / _slot_path(entry)
        _check_slot_target(target, base if override is None else None)
    _guard_cache(doc, target)
    if not target.is_dir():
        if not ensure:
            raise StationError(3, f"WS_SLOT_MISSING: chưa có thư mục {target}")
        target.mkdir(parents=True, exist_ok=True)
    return target


def merge_station_json(existing, incoming):
    merged = {**incoming, **existing}
    if "slots" in existing or "slots" in incoming:
        merged["slots"] = {**incoming.get("slots", {}), **existing.get("slots", {})}
    return merged


def _write_station(path, data):
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def init_station(station=None):
    doc = _manifest()
    base, _ = _root(doc, station)
    path = base / "station.json"
    _check_slot_target(path, base)
    existing = _read_object(path, "WS_BAD_STATION_JSON", optional=True)
    _validate_slots(existing.get("slots", {}), "WS_BAD_STATION_JSON")
    incoming = {"repo": doc["repo_key"], "clients": doc.get("clients", False),
                "slots": doc.get("slots", {})}
    directories = [base / relative for relative in doc.get("standalone_scaffold", [])]
    for directory in directories:
        _check_slot_target(directory, base)
        _guard_cache(doc, directory)
    base.mkdir(parents=True, exist_ok=True)
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)
    _write_station(path, merge_station_json(existing, incoming))
    return base


def main(argv=None):
    parser = StationParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("root", "slot", "init"):
        command = commands.add_parser(name)
        command.add_argument("--station")
        if name != "init":
            command.add_argument("--entity")
        if name == "slot":
            command.add_argument("key")
            command.add_argument("--client")
            command.add_argument("--ensure", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "root":
            path = resolve_root(args.station, args.entity)
        elif args.command == "slot":
            path = resolve_slot(args.key, client=args.client, ensure=args.ensure,
                                station=args.station, entity=args.entity)
        else:
            path = init_station(args.station)
        print(path)
        return 0
    except DelegatedError as error:
        sys.stderr.write(str(error))
        return error.code
    except StationError as error:
        print(error, file=sys.stderr)
        return error.code
    except (OSError, RuntimeError, ValueError) as error:
        print(f"WS_BAD_CONFIG: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
