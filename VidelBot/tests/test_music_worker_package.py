"""The active clone worker is namespaced separately from archived upstream code."""


def test_legacy_plugin_inventory_never_clones_or_installs_external_code():
    from music_worker.AoiMusic.plugins import ALL_MODULES
    from pathlib import Path
    import music_worker.AoiMusic.plugins as plugins

    source = Path(plugins.__file__).read_text()
    assert "subprocess" not in source
    assert "pip install" not in source
    assert "git clone" not in source
    assert "AoiMusic.plugins.bot.start" in ALL_MODULES
    assert "AoiMusic.plugins.play.play" in ALL_MODULES


def test_aoi_music_package_is_inert_and_legacy_module_paths_are_compatible():
    import music_worker.AoiMusic as aoimusic
    import music_worker.engine as compatibility_engine
    from music_worker.AoiMusic.clone_worker import engine as clone_engine

    assert "per-clone runtime" in aoimusic.__doc__
    assert compatibility_engine is clone_engine
    assert clone_engine.__package__ == "music_worker.AoiMusic.clone_worker"
    assert hasattr(clone_engine, "MusicWorkerEngine")
