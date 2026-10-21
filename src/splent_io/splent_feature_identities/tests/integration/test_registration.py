"""Whether a provider may open accounts, and what it says when it may not.

Products are closed by default: signup is the optional feature that opens
registration. The provider features (orcid, github) ask this feature before
they create an account, so they all follow the same rule and say the same
thing.
"""

import pytest

from splent_io.splent_feature_identities.services import (
    SIGNUP_BLUEPRINT,
    IdentitiesService,
)


@pytest.fixture
def without_signup(test_app, monkeypatch):
    """The product as if it did not install signup."""
    monkeypatch.delitem(test_app.blueprints, SIGNUP_BLUEPRINT, raising=False)


def test_signup_is_known_by_its_blueprint():
    assert SIGNUP_BLUEPRINT == "signup"


def test_with_signup_registration_is_open(test_app):
    if SIGNUP_BLUEPRINT not in test_app.blueprints:
        pytest.skip("the product does not install signup")

    with test_app.app_context():
        assert IdentitiesService().registration_is_open() is True


def test_without_signup_registration_is_closed(test_app, without_signup):
    with test_app.app_context():
        assert IdentitiesService().registration_is_open() is False


def test_the_message_names_the_provider_and_asks_for_an_administrator(test_app):
    with test_app.test_request_context():
        message = IdentitiesService().closed_registration_message("ORCID")

    assert "ORCID" in message
    assert "administrator" in message
    assert "connect ORCID from your profile" in message


def test_the_message_speaks_spanish(test_app, monkeypatch):
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    if "es" not in supported:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "es"]
        )

    with test_app.test_request_context():
        from flask import session

        session["locale"] = "es"
        message = IdentitiesService().closed_registration_message("GitHub")

    assert "administrador" in message
    assert "GitHub" in message
