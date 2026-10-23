"""How the environment turns into this feature's settings."""

import pytest
from flask import Flask

from splent_io.splent_feature_identities.config import (
    DEFAULT_OAUTH_TIMEOUT,
    inject_config,
)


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


def test_the_callbacks_are_built_from_the_request_when_nothing_sets_a_base(
    monkeypatch,
):
    monkeypatch.delenv("OAUTH_REDIRECT_BASE_URL", raising=False)

    assert _settings()["OAUTH_REDIRECT_BASE_URL"] == ""


@pytest.mark.parametrize(
    "value, expected",
    [
        ("https://www.uvlhub.io", "https://www.uvlhub.io"),
        ("https://www.uvlhub.io/", "https://www.uvlhub.io"),
        (" http://localhost:5012/ ", "http://localhost:5012"),
    ],
)
def test_the_base_of_the_callbacks_loses_its_trailing_slash(
    monkeypatch, value, expected
):
    monkeypatch.setenv("OAUTH_REDIRECT_BASE_URL", value)

    assert _settings()["OAUTH_REDIRECT_BASE_URL"] == expected


@pytest.mark.parametrize("value", ["www.uvlhub.io", "ftp://uvlhub.io", "/uvlhub"])
def test_a_base_that_is_not_an_address_is_ignored(monkeypatch, caplog, value):
    """A callback built on it would never match the one registered with the
    provider, so it is built from the request instead, and the log says so."""
    monkeypatch.setenv("OAUTH_REDIRECT_BASE_URL", value)

    assert _settings()["OAUTH_REDIRECT_BASE_URL"] == ""
    assert "OAUTH_REDIRECT_BASE_URL" in caplog.text


def test_a_provider_gets_ten_seconds_when_nothing_sets_the_timeout(monkeypatch):
    monkeypatch.delenv("OAUTH_TIMEOUT", raising=False)

    assert _settings()["OAUTH_TIMEOUT"] == DEFAULT_OAUTH_TIMEOUT == 10


@pytest.mark.parametrize("value, expected", [("5", 5.0), (" 2.5 ", 2.5)])
def test_the_timeout_is_read_in_seconds(monkeypatch, value, expected):
    monkeypatch.setenv("OAUTH_TIMEOUT", value)

    assert _settings()["OAUTH_TIMEOUT"] == expected


@pytest.mark.parametrize("value", ["", "0", "-3", "soon"])
def test_a_timeout_that_is_not_a_positive_number_is_the_default(monkeypatch, value):
    """Never "wait forever", which is what no timeout at all would be."""
    monkeypatch.setenv("OAUTH_TIMEOUT", value)

    assert _settings()["OAUTH_TIMEOUT"] == DEFAULT_OAUTH_TIMEOUT
