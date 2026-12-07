"""The active clone worker is namespaced separately from archived upstream code."""


def test_aoi_music_package_is_inert_and_legacy_module_paths_are_compatible():
    import music_worker.AoiMusic as aoimusic
    import music_worker.engine as compatibility_engine
    from music_worker.AoiMusic.clone_worker import engine as clone_engine

    assert "isolated, per-clone runtime" in aoimusic.__doc__
    assert compatibility_engine is clone_engine
    assert clone_engine.__package__ == "music_worker.AoiMusic.clone_worker"
    assert hasattr(clone_engine, "MusicWorkerEngine")
