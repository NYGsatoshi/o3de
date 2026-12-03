"""Focused DCCsi Dynaconf smoke test (fork verification only)."""
import json
import os
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from dynaconf import Dynaconf, LazySettings, settings as global_settings

assert version("dynaconf") == "3.2.13", version("dynaconf")
root = Path("Gems/AtomLyIntegration/TechnicalArt/DccScriptingInterface").resolve()
for folder in (root, root / "Tools/DCC/Maya", root / "Tools/DCC/Blender", root / "Tools/IDE/Wing"):
    path = folder / "settings.json"
    expected = json.loads(path.read_text(encoding="utf-8"))
    config = Dynaconf(envar_prefix="DYNACONF", settings_files=[str(path), str(folder / ".secrets.json")])
    config.setenv()
    for key, value in expected.items():
        # LOAD_DOTENV is a configuration option; check application values only.
        if key == "LOAD_DOTENV":
            continue
        assert config.get(key) == value, (folder, key, config.get(key), value)
    print("PASS:", folder.relative_to(root), "settings load and setenv")

with TemporaryDirectory() as tmp:
    path = Path(tmp) / "settings.json"
    path.write_text(json.dumps({"DCCSI_SMOKE_VALUE": 10, "DCCSI_SMOKE_TEXT": "base"}), encoding="utf-8")
    local = path.with_name("settings.local.json")
    local.write_text(json.dumps({"DCCSI_SMOKE_TEXT": "local"}), encoding="utf-8")
    config = Dynaconf(envar_prefix="DYNACONF", settings_files=[str(path)])
    assert config.get("DCCSI_SMOKE_TEXT") == "local"
    os.environ["DYNACONF_DCCSI_SMOKE_VALUE"] = "42"
    config.reload()
    assert config.get("DCCSI_SMOKE_VALUE") == 42
    assert config.as_dict()["DCCSI_SMOKE_VALUE"] == 42
    config.set("DCCSI_SMOKE_EXTRA", "ok")
    assert config.DCCSI_SMOKE_EXTRA == "ok"
    os.environ.pop("DYNACONF_DCCSI_SMOKE_VALUE")

assert isinstance(global_settings, LazySettings)
print("PASS: local settings, environment override, reload, dictionary access and legacy singleton")
