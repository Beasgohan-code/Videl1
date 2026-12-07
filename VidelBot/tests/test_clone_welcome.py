from clone_welcome import format_clone_welcome


def test_clone_welcome_interpolates_known_fields_as_html_and_preserves_unknowns():
    rendered = format_clone_welcome(
        "Hi {mention} ({first}/{last}) <code>{id}</code> @{username} {bot_mention} {unknown}",
        first="<A & B>", last='"Last"', user_id=42,
        username="name&x", bot_username="MusicBot")

    assert rendered == (
        'Hi <a href="tg://user?id=42">&lt;A &amp; B&gt;</a> '
        '(&lt;A &amp; B&gt;/&quot;Last&quot;) <code>42</code> '
        '@name&amp;x @MusicBot {unknown}')


def test_clone_welcome_handles_missing_values():
    assert format_clone_welcome("Welcome {mention} {username}", user_id=7) == (
        'Welcome <a href="tg://user?id=7">friend</a> ')
