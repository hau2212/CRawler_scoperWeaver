"""Session fingerprint: preference cookies shared by every role before login are not a session mix-up."""

from mythcrawl.network.capture import session_fingerprint


def test_preference_cookies_are_ignored_session_cookies_count() -> None:
    prefs = {"Cookie": "welcomebanner_status=dismiss; cookieconsent_status=dismiss; language=en"}
    assert session_fingerprint(prefs) == ""
    a = session_fingerprint({"Cookie": "welcomebanner_status=dismiss; token=eyJhbGciOiJSUzI1NiJ9.aaaa"})
    b = session_fingerprint({"Cookie": "welcomebanner_status=dismiss; token=eyJhbGciOiJSUzI1NiJ9.bbbb"})
    assert a and b and a != b
    assert session_fingerprint({"Cookie": "session_role=customer"})            # named like a session
    assert session_fingerprint({"Authorization": "Bearer x"})
    # cookie order does not change the fingerprint
    assert session_fingerprint({"Cookie": "sid=1; theme=dark"}) == session_fingerprint({"Cookie": "theme=dark; sid=1"})
