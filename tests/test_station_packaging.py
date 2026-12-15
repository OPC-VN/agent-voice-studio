import sys
from pathlib import Path

import pytest

from voice_studio import _env

ROOT = Path(__file__).resolve().parents[1]
ROOT_MANIFEST = ROOT / "workspace.station.json"
PACKAGED_MANIFEST = ROOT / "voice_studio" / "_data" / ROOT_MANIFEST.name


def test_packaged_manifest_matches_checkout_bytes():
    assert PACKAGED_MANIFEST.is_file()
    assert PACKAGED_MANIFEST.read_bytes() == ROOT_MANIFEST.read_bytes()


def test_station_manifest_path_uses_package_without_checkout(monkeypatch, tmp_path):
    installed_module = tmp_path / "site-packages" / "voice_studio" / "_env.py"
    monkeypatch.setattr(_env, "__file__", str(installed_module))

    manifest = _env.station_manifest_path()

    assert manifest == PACKAGED_MANIFEST
    assert manifest.read_bytes() == ROOT_MANIFEST.read_bytes()


def test_station_manifest_path_prefers_checkout():
    assert _env.station_manifest_path() == ROOT_MANIFEST


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib requires Python 3.11+")
def test_station_manifest_is_declared_as_package_data():
    import tomllib

    with (ROOT / "pyproject.toml").open("rb") as config_file:
        config = tomllib.load(config_file)
    package_data = config["tool"]["setuptools"].get("package-data", {})
    assert "_data/*.json" in package_data.get("voice_studio", [])
