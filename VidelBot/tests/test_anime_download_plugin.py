from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _command_names(source: str, assignment: str) -> set[str]:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == assignment
            for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            return {str(item[0]) for item in value}
    raise AssertionError(f"{assignment} not found")


def test_anime_plugin_uses_unique_namespaced_commands():
    manifest = yaml.safe_load((ROOT / "plugins/anime_download/plugin.yaml").read_text())
    commands = [item["name"] for item in manifest["commands"]]
    assert len(commands) == len(set(commands))
    assert not ({"anime", "schedule", "ongoing", "help"} & set(commands))
    assert {"animewatch", "animeauto", "animemap", "animeunmap", "animemaps"} <= set(commands)

    core = (ROOT / "core/commands.py").read_text()
    user_commands = _command_names(core, "USER_COMMANDS")
    group_commands = _command_names(core, "GROUP_COMMANDS")
    assert not ({"animewatch", "animeongoing", "animeschedule", "animehelp"} & user_commands)
    assert not ({"animewatch", "animeongoing", "animeschedule", "animehelp"} & group_commands)
    assert manifest.get("enabled") is False
    assert "disabled" in manifest["description"].lower()



def test_anime_plugin_registers_each_command_once_and_never_loads_upstream_handlers():
    manifest = yaml.safe_load((ROOT / "plugins/anime_download/plugin.yaml").read_text())
    plugin = (ROOT / "plugins/anime_download/plugin.py").read_text()
    tree = ast.parse(plugin)
    registered = Counter()
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            for item in ast.walk(decorator):
                if not (isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                        and item.func.attr == "command" and item.args):
                    continue
                arg = item.args[0]
                values = [arg] if isinstance(arg, ast.Constant) else getattr(arg, "elts", [])
                registered.update(str(value.value) for value in values if isinstance(value, ast.Constant))

    manifest_names = [command["name"] for command in manifest["commands"]]
    assert set(registered) == set(manifest_names)
    assert all(count == 1 for count in registered.values())
    assert "cantarella.telegram" not in plugin

    index = json.loads((ROOT / "plugins/index.json").read_text())
    assert next(p for p in index["plugins"] if p["name"] == "anime_download")["version"] == manifest["version"]
    assert manifest["author"] == "Videl"
    assert "config_schema" in manifest


def test_anime_upstream_license_and_vendored_scrapers_are_present():
    assert (ROOT / "Anime/LICENSE").is_file()
    assert "GNU GENERAL PUBLIC LICENSE" in (ROOT / "Anime/LICENSE").read_text()[:256]
    assert (ROOT / "Anime/cantarella/scraper/anikoto.py").is_file()
    assert (ROOT / "Anime/cantarella/scraper/animesalt.py").is_file()
    assert (ROOT / "Anime/cantarella/scraper/base.py").is_file()
    assert (ROOT / "Anime/binary/N_m3u8DL-RE").is_file()
    assert (ROOT / "Anime/binary/N_m3u8DL-RE.exe").is_file()


def test_anime_plugin_has_lifecycle_and_mapping_auto_download_controls():
    plugin = (ROOT / "plugins/anime_download/plugin.py").read_text()
    for symbol in (
        "async def startup(",
        "async def on_enable(",
        "async def on_disable(",
        "async def on_configure(",
        "async def _auto_cycle(",
        "async def animemap_cmd(",
        "async def animeunmap_cmd(",
        "async def animeauto_cmd(",
    ):
        assert symbol in plugin

    index = json.loads((ROOT / "plugins/index.json").read_text())
    entry = next(item for item in index["plugins"] if item["name"] == "anime_download")
    assert "disabled" in entry["description"].lower()
    assert "ANIME_EPISODE_DOWNLOADS_ENABLED = False" in plugin
    assert "if not ANIME_EPISODE_DOWNLOADS_ENABLED:" in plugin
    callback = plugin.split("async def anime_download_callback", 1)[1]
    assert callback.index("if not ANIME_EPISODE_DOWNLOADS_ENABLED:") < callback.index("if not plugin_enabled")


def test_source_validation_and_title_normalization_are_safe():
    import unicodedata
    from urllib.parse import urlsplit

    source_path = ROOT / "plugins/anime_download/plugin.py"
    tree = ast.parse(source_path.read_text())
    needed = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "_SUPPORTED_HOSTS"
            for target in node.targets
        ):
            needed.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in {"_supported_source", "_normalize_title"}:
            needed.append(node)
    helpers = {"urlsplit": urlsplit, "unicodedata": unicodedata}
    exec(compile(ast.fix_missing_locations(ast.Module(body=needed, type_ignores=[])), str(source_path), "exec"), helpers)

    source = helpers["_supported_source"]
    normalize = helpers["_normalize_title"]
    assert source("https://anikototv.to/watch/example") == "anikoto"
    assert source("https://www.animesalt.to/title/example") == "animesalt"
    assert source("https://anikototv.to.attacker.example/watch") is None
    assert source("https://anikototv.to:8443/watch") is None
    assert source("https://user@anikototv.to/watch") is None
    assert normalize(" Ａｎｉｍｅ: 進撃の巨人 ") == "anime 進撃の巨人"
