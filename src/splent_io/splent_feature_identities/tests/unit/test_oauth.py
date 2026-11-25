"""The registry every sign-in provider joins.

A provider feature describes itself with an OAuthProvider and registers it
with register_oauth_provider. These tests use a bare Flask app, or the
product's for what needs its translations, and never reach a provider.
"""

import logging
from types import SimpleNamespace

import pytest
from flask import Flask

from splent_io.splent_feature_identities.oauth import (
    OAuthProvider,
    ProviderAccount,
    ProviderError,
    callback_url,
    fetch_json,
    is_configured,
    oauth_client,
    oauth_for,
    oauth_provider,
    oauth_providers,
    register_oauth_provider,
)


def _provider(**overrides):
    values = dict(
        name="acme",
        label="Acme ID",
        authorize_url="https://acme.example/authorize",
        access_token_url="https://acme.example/token",
        callback_endpoint="acme_callback",
        client_id_setting="ACME_CLIENT_ID",
        client_secret_setting="ACME_CLIENT_SECRET",
        fetch_account=lambda client, token: ProviderAccount(provider_id="1"),
        scope="read:user",
    )
    values.update(overrides)
    return OAuthProvider(**values)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(
        ACME_CLIENT_ID="client-id",
        ACME_CLIENT_SECRET="client-secret",
        OAUTH_TIMEOUT=4,
        SERVER_NAME="hub.example",
    )

    @app.route("/acme/authorize")
    def acme_callback():
        return ""

    return app


def test_a_registered_provider_is_found_by_its_name(app):
    provider = _provider()
    register_oauth_provider(app, provider)

    assert oauth_provider("acme", app) is provider
    assert oauth_providers(app) == {"acme": provider}
    assert oauth_provider("nobody", app) is None


def test_its_client_carries_the_credentials_scope_and_timeout(app):
    register_oauth_provider(app, _provider())

    client = oauth_client("acme", app)

    assert client.client_id == "client-id"
    assert client.client_secret == "client-secret"
    assert client.authorize_url == "https://acme.example/authorize"
    assert client.access_token_url == "https://acme.example/token"
    assert client.client_kwargs["scope"] == "read:user"
    # Every request the client makes gives up after OAUTH_TIMEOUT seconds.
    assert client.client_kwargs["default_timeout"] == 4


def test_a_provider_may_add_options_of_its_own_to_its_client(app):
    register_oauth_provider(
        app,
        _provider(client_kwargs={"token_endpoint_auth_method": "client_secret_post"}),
    )

    kwargs = oauth_client("acme", app).client_kwargs
    assert kwargs["token_endpoint_auth_method"] == "client_secret_post"
    assert kwargs["default_timeout"] == 4


def test_without_a_timeout_setting_the_client_still_has_one(app):
    del app.config["OAUTH_TIMEOUT"]
    register_oauth_provider(app, _provider())

    assert oauth_client("acme", app).client_kwargs["default_timeout"] == 10


def test_every_provider_shares_the_one_registry(app):
    register_oauth_provider(app, _provider())
    register_oauth_provider(app, _provider(name="zeta", label="Zeta"))

    registry = oauth_for(app)
    assert oauth_for(app) is registry
    assert {"acme", "zeta"} <= set(registry._registry)


def test_without_its_credentials_a_provider_is_off_and_the_log_says_so(app, caplog):
    del app.config["ACME_CLIENT_SECRET"]

    with caplog.at_level(logging.WARNING, logger=app.logger.name):
        register_oauth_provider(app, _provider())

    assert is_configured(oauth_provider("acme", app), app) is False
    assert "ACME_CLIENT_ID/ACME_CLIENT_SECRET not configured" in caplog.text
    assert "Acme ID" in caplog.text


def test_with_both_credentials_a_provider_is_on(app):
    register_oauth_provider(app, _provider())

    assert is_configured(oauth_provider("acme", app), app) is True


def test_the_callback_is_built_from_the_request_by_default(app):
    with app.test_request_context(base_url="http://hub.example"):
        assert callback_url(_provider()) == "http://hub.example/acme/authorize"


def test_the_callback_is_built_on_the_public_address_when_one_is_set(app):
    """Whatever Host header the request carries, the callback is the one
    registered with the provider."""
    app.config["OAUTH_REDIRECT_BASE_URL"] = "https://hub.example.org"

    with app.test_request_context(base_url="http://internal:5000"):
        assert callback_url(_provider()) == "https://hub.example.org/acme/authorize"


def test_a_public_address_written_with_a_trailing_slash_builds_the_same(app):
    """The boot puts the product's value in app.config as written, so the
    slash config.base_url drops from the environment's is dropped here."""
    app.config["OAUTH_REDIRECT_BASE_URL"] = "https://hub.example.org/"

    with app.test_request_context(base_url="http://internal:5000"):
        assert callback_url(_provider()) == "https://hub.example.org/acme/authorize"


# --- reading the provider's API -------------------------------------------


class _Response:
    def __init__(self, status_code=200, payload=None, error=None):
        self.status_code = status_code
        self._payload = payload
        self._error = error

    def json(self):
        if self._error is not None:
            raise self._error
        return self._payload


class _Client:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def get(self, path, token=None):
        self.calls.append((path, token))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _fetch(test_app, answer):
    client = _Client(answer)
    with test_app.test_request_context():
        return fetch_json(client, _provider(), "user", {"access_token": "t"}), client


def test_the_answer_is_read_as_json_with_the_token(test_app):
    data, client = _fetch(test_app, _Response(payload={"id": 7}))

    assert data == {"id": 7}
    assert client.calls == [("user", {"access_token": "t"})]


@pytest.mark.parametrize(
    "answer, words",
    [
        (TimeoutError("read timed out"), "Could not reach Acme ID"),
        (_Response(status_code=429), "Acme ID is rate limiting requests"),
        (_Response(status_code=500), "Acme ID did not answer as expected"),
        (_Response(status_code=401), "Acme ID did not answer as expected"),
        (_Response(error=ValueError("not json")), "Acme ID did not answer as expected"),
    ],
    ids=["timeout", "rate limited", "server error", "refused", "not json"],
)
def test_a_provider_that_fails_raises_a_message_for_the_person(test_app, answer, words):
    with pytest.raises(ProviderError) as error:
        _fetch(test_app, answer)

    assert words in str(error.value)


def test_what_went_wrong_goes_to_the_log_and_not_to_the_person(test_app, caplog):
    with pytest.raises(ProviderError) as error:
        _fetch(test_app, _Response(status_code=503))

    assert "503" in caplog.text
    assert "503" not in str(error.value)


def test_a_provider_account_without_a_verified_address_says_none():
    account = ProviderAccount(provider_id="1")

    assert account.email is None
    assert account.details == {}
    # Frozen: what the provider said is not edited on the way.
    with pytest.raises(AttributeError):
        account.email = "typed@example.com"


def test_account_url_is_optional():
    assert _provider().account_url is None
    provider = _provider(
        account_url=lambda identity: f"https://acme.example/{identity.provider_id}"
    )

    assert (
        provider.account_url(SimpleNamespace(provider_id="9"))
        == "https://acme.example/9"
    )
