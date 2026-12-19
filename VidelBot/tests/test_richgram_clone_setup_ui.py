"""Clone setup offers Manager and File Store before the connection method."""
from tests.harness import load_all

load_all()


def test_clone_setup_has_private_mode_picker_and_preserves_internal_profile_slug():
    from filestore.main_bot.plugins import create_bot
    from pathlib import Path

    source = Path("filestore/main_bot/plugins/create_bot.py").read_text()
    assert "Choose your clone mode" in source
    assert "Manager · group management" in source
    assert "File Store · file sharing" in source
    assert 'clone_profile=data.get("clone_profile", "nobara")' in source
    assert "await _register_clone(client, message.from_user, status_msg, state)" in source
