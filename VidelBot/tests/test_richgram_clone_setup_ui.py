"""Clone setup defaults new registrations to Nobara without a mode picker."""
from tests.harness import load_all

load_all()


def test_clone_setup_has_no_mode_or_profile_callback():
    from filestore.main_bot.plugins import create_bot
    from pathlib import Path

    assert not hasattr(create_bot, "creation_profile_callback")
    assert not hasattr(create_bot, "_show_creation_profiles")
    source = Path("filestore/main_bot/plugins/create_bot.py").read_text()
    assert "clone_mode_" not in source
    assert '"filestore", "music"' not in source
    assert 'clone_profile=data.get("clone_profile", "nobara")' in source
    assert "await _register_clone(client, message.from_user, status_msg, state)" in source
