"""Only supported AniList, Anime downloader, and Widget plugins remain bundled."""
import json
from pathlib import Path

from tests.harness import load_all

load_all()


def test_only_anilist_and_widget_plugins_are_bundled_or_advertised():
    from core.commands import GROUP_COMMANDS, USER_COMMANDS
    from core.plugin_manager import plugin_manager

    kept = {"anilist", "anime_download", "widget"}
    plugin_manager.set_plugins_dir(Path("plugins"))
    discovered = plugin_manager.discover()
    assert set(discovered) == kept

    index = json.loads(Path("plugins/index.json").read_text(encoding="utf-8"))
    assert {plugin["name"] for plugin in index["plugins"]} == kept
    assert (Path("plugins/anilist/plugin.py")).is_file()
    assert (Path("plugins/anime_download/plugin.py")).is_file()
    assert (Path("plugins/widget/plugin.py")).is_file()

    removed_commands = {
        "imdb", "mdl", "mydramalist", "exportsession", "gensession", "gsettings",
        "gban", "gunban", "kick", "mute", "unmute", "warn", "warns", "faq", "modcase",
    }
    advertised = {name for group in (USER_COMMANDS, GROUP_COMMANDS) for name, _ in group}
    assert removed_commands.isdisjoint(advertised)
    assert {"anime", "manga", "character"} <= advertised

    removed_dirs = {"exportsession", "group_cases", "group_knowledge", "group_mod", "imdb", "mydramalist"}
    assert all(not (Path("plugins") / name).exists() for name in removed_dirs)
