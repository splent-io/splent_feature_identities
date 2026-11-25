"""How the environment turns into this feature's settings, through the
framework, as the boot resolves them."""

import tomllib
from pathlib import Path

import pytest
from flask import Flask

from splent_io.splent_feature_identities.config import inject_config
from splent_io.splent_feature_identities.oauth import (
    DEFAULT_OAUTH_TIMEOUT,
    public_url,
)

schema = pytest.importorskip("splent_framework.params.schema")
runtime = pytest.importorskip("splent_framework.params.runtime")

PYPROJECT = Path(__file__).resolve().parents[5] / "pyproject.toml"


def _app():
    """An app with this feature's settings resolved as the boot does."""
    if not PYPROJECT.is_file():
        pytest.skip("an installed package ships no pyproject.toml")
    with open(PYPROJECT, "rb") as handle:
        declared = schema.read_pyproject(
            "splent_feature_identities", tomllib.load(handle)
        )
    app = Flask(__name__)
    registry = runtime.ParamRegistry()
    registry.add(declared)
    app.extensions[runtime.PARAMS_KEY] = registry
    inject_config(app)
    runtime.resolve_feature(app, "splent_io.splent_feature_identities")
    return app


def _settings():
    return _app().config


def test_the_password_hint_is_off_when_nothing_sets_it(monkeypatch):
    monkeypatch.delenv("EXTERNAL_LOGIN_PASSWORD_HINT", raising=False)

    assert _settings()["EXTERNAL_LOGIN_PASSWORD_HINT"] is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", " true "])
def test_the_password_hint_turns_on_with_a_yes(monkeypatch, value):
    monkeypatch.setenv("EXTERNAL_LOGIN_PASSWORD_HINT", value)

    assert _settings()["EXTERNAL_LOGIN_PASSWORD_HINT"] is True


@pytest.mark.parametrize("value", ["", "0", "false", "no"])
def test_a_no_leaves_the_password_hint_off(monkeypatch, value):
    monkeypatch.setenv("EXTERNAL_LOGIN_PASSWORD_HINT", value)

    assert _settings()["EXTERNAL_LOGIN_PASSWORD_HINT"] is False


def test_a_typo_in_the_password_hint_stops_the_boot(monkeypatch):
    """A typo in a .env must not start telling strangers which accounts
    exist, nor leave the product's choice unseen: the start stops."""
    monkeypatch.setenv("EXTERNAL_LOGIN_PASSWORD_HINT", "maybe")

    with pytest.raises(schema.ParamError, match="EXTERNAL_LOGIN_PASSWORD_HINT"):
        _settings()


def test_the_callbacks_are_built_from_the_request_when_nothing_sets_a_base(
    monkeypatch,
):
    monkeypatch.delenv("OAUTH_REDIRECT_BASE_URL", raising=False)

    assert _settings()["OAUTH_REDIRECT_BASE_URL"] == ""


@pytest.mark.parametrize(
    "value, expected",
    [
        ("https://hub.example.org", "https://hub.example.org/callback"),
        ("https://hub.example.org/", "https://hub.example.org/callback"),
        ("http://localhost:5012/", "http://localhost:5012/callback"),
    ],
)
def test_the_callbacks_are_built_on_the_base_without_its_trailing_slash(
    monkeypatch, value, expected
):
    monkeypatch.setenv("OAUTH_REDIRECT_BASE_URL", value)
    app = _app()
    app.add_url_rule("/callback", "callback", lambda: "")

    with app.test_request_context("/", base_url="http://internal:5000"):
        assert public_url("callback") == expected


@pytest.mark.parametrize("value", ["hub.example.org", "ftp://hub.example.org", "/hub"])
def test_a_base_that_is_not_an_address_stops_the_boot(monkeypatch, value):
    """A callback built on it would never match the one registered with the
    provider, so the start stops and names the key."""
    monkeypatch.setenv("OAUTH_REDIRECT_BASE_URL", value)

    with pytest.raises(schema.ParamError, match="OAUTH_REDIRECT_BASE_URL"):
        _settings()


def test_a_provider_gets_ten_seconds_when_nothing_sets_the_timeout(monkeypatch):
    monkeypatch.delenv("OAUTH_TIMEOUT", raising=False)

    assert _settings()["OAUTH_TIMEOUT"] == DEFAULT_OAUTH_TIMEOUT == 10


@pytest.mark.parametrize("value, expected", [("5", 5.0), (" 2.5 ", 2.5)])
def test_the_timeout_is_read_in_seconds(monkeypatch, value, expected):
    monkeypatch.setenv("OAUTH_TIMEOUT", value)

    assert _settings()["OAUTH_TIMEOUT"] == expected


def test_an_empty_timeout_is_the_default(monkeypatch):
    monkeypatch.setenv("OAUTH_TIMEOUT", "")

    assert _settings()["OAUTH_TIMEOUT"] == DEFAULT_OAUTH_TIMEOUT


@pytest.mark.parametrize("value", ["0", "-3", "soon"])
def test_a_timeout_that_is_not_a_positive_number_stops_the_boot(monkeypatch, value):
    """Never "wait forever", which is what no timeout at all would be."""
    monkeypatch.setenv("OAUTH_TIMEOUT", value)

    with pytest.raises(schema.ParamError, match="OAUTH_TIMEOUT"):
        _settings()
