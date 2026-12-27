"""Shared by all tests: known login in memory (no auth.json on the disk), own data folder per test,
freshly created application (app.setup) and a session cookie for requests."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(HERE, ".."))          # pc/M5.py replaces the M5 module of the firmware

import pytest  # noqa: E402

import auth  # noqa: E402

TEST_USER, TEST_PASSWORD = "admin", "test-password-1"


def session_cookie():
    """'Cookie: sid=...\\r\\n' for requests in tests."""
    return "Cookie: sid={}\r\n".format(auth.login("test"))


@pytest.fixture(autouse=True)
def _known_login():
    auth._auth = auth._make(TEST_USER, TEST_PASSWORD, "")
    auth._sessions.clear()
    auth._fails.clear()
    import webserver
    webserver.HTTPS.update(active=False, port=443, msg="")
    yield
    auth._auth = None
    auth._sessions.clear()
    auth._fails.clear()


@pytest.fixture
def demo(tmp_path, monkeypatch):
    """Application as after the start: settings in tmp_path, app.setup, web server connected.
    -> (cfg, saved) ; saved counts how often it was saved."""
    import app
    import config_store
    import logo
    import webserver
    monkeypatch.setattr(config_store, "_data_dir", str(tmp_path))
    monkeypatch.setattr(logo, "PATH", str(tmp_path / "logo.bmp"))
    cfg = config_store.load_config()
    saved = []

    def save_now():
        app.to_config(cfg)
        config_store.save_config(cfg)
        saved.append(1)


    app.setup(cfg, save_now)
    webserver.CFG = cfg
    webserver.save_now = save_now
    yield cfg, saved
    webserver.CFG = None
    webserver.save_now = None
