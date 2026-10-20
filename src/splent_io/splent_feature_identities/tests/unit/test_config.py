"""How the environment turns into this feature's settings."""

import pytest
from flask import Flask

from splent_io.splent_feature_identities.config import inject_config


def _settings():
    app = Flask(__name__)
    inject_config(app)
    return app.config


def test_the_password_hint_is_off_when_nothing_sets_it(monkeypatch):
    monkeypatch.delenv("EXTERNAL_LOGIN_PASSWORD_HINT", raising=False)

    assert _settings()["EXTERNAL_LOGIN_PASSWORD_HINT"] is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", " true "])
def test_the_password_hint_turns_on_with_a_yes(monkeypatch, value):
    monkeypatch.setenv("EXTERNAL_LOGIN_PASSWORD_HINT", value)

    assert _settings()["EXTERNAL_LOGIN_PASSWORD_HINT"] is True


@pytest.mark.parametrize("value", ["", "0", "false", "no", "on", "maybe"])
def test_anything_else_leaves_the_password_hint_off(monkeypatch, value):
    """A typo in a .env must not start telling strangers which accounts
    exist."""
    monkeypatch.setenv("EXTERNAL_LOGIN_PASSWORD_HINT", value)

    assert _settings()["EXTERNAL_LOGIN_PASSWORD_HINT"] is False
