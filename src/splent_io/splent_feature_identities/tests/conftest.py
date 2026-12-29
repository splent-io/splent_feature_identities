from splent_framework.fixtures.fixtures import *  # noqa: F401,F403

import pytest
from flask import redirect

from splent_io.splent_feature_identities.oauth import (
    _PROVIDERS,
    OAuthProvider,
    ProviderAccount,
    oauth_for,
    register_oauth_provider,
)

# A sign-in through a provider opens an account only where the product
# installs signup (IdentitiesService.registration_is_open), and identities
# does not require it: a product without signup is closed. Most of the
# flow's tests open one, so they run with signup, and the neutral app of
# the release gate holds it because the tests import it. The tests of a
# closed product take its blueprint out.
try:
    from splent_io.splent_feature_signup import signup_bp  # noqa: F401
except ImportError:  # a product without signup, which skips those tests
    pass


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "opens_accounts: opens an account through the provider, skipped on a "
        "product without signup",
    )


@pytest.fixture(autouse=True)
def _signup_it_needs(request):
    if request.node.get_closest_marker("opens_accounts") is None:
        return
    if "signup" not in request.getfixturevalue("test_app").blueprints:
        pytest.skip("this product does not install signup")


#: The provider the tests sign in with. No feature registers it, so the
#: tests do not depend on which provider features the product installs.
FAKE = "acme"
FAKE_LABEL = "Acme ID"


class FakeOAuth:
    """What the tests make the provider answer.

    ``account`` is who signed in (a ProviderAccount), or an exception for
    the provider failing to say. ``token_error`` makes the token exchange
    fail, as a forged or replayed callback does.
    """

    def __init__(self):
        self.account = ProviderAccount(
            provider_id="acme-1", username="ada", details={"name": "Ada"}
        )
        self.token_error = None
        self.redirected_to = None

    def client(self):
        fake = self

        class Client:
            def authorize_redirect(self, redirect_uri):
                fake.redirected_to = redirect_uri
                return redirect("https://acme.example/authorize")

            def authorize_access_token(self):
                if fake.token_error is not None:
                    raise fake.token_error
                return {"access_token": "token"}

        return Client()

    def fetch_account(self, client, token):
        if isinstance(self.account, Exception):
            raise self.account
        return self.account


@pytest.fixture
def fake_oauth(test_app, monkeypatch):
    """A provider called acme on the product's registry, configured, whose
    OAuth client never leaves the process. Removed when the test ends."""
    fake = FakeOAuth()
    provider = OAuthProvider(
        name=FAKE,
        label=FAKE_LABEL,
        authorize_url="https://acme.example/authorize",
        access_token_url="https://acme.example/token",
        # Any route of the product: the flow only builds its address.
        callback_endpoint="identities.view_identities",
        client_id_setting="ACME_CLIENT_ID",
        client_secret_setting="ACME_CLIENT_SECRET",
        fetch_account=lambda client, token: fake.fetch_account(client, token),
        account_url=lambda identity: f"https://acme.example/{identity.provider_id}",
    )
    monkeypatch.setitem(test_app.config, "ACME_CLIENT_ID", "client-id")
    monkeypatch.setitem(test_app.config, "ACME_CLIENT_SECRET", "client-secret")
    register_oauth_provider(test_app, provider)
    monkeypatch.setattr(
        "splent_io.splent_feature_identities.flow.oauth_client",
        lambda name, app=None: fake.client(),
    )
    fake.provider = provider
    yield fake
    test_app.extensions[_PROVIDERS].pop(FAKE, None)
    registry = oauth_for(test_app)
    registry._registry.pop(FAKE, None)
    registry._clients.pop(FAKE, None)


class Mailbox(list):
    """Every mail the product sent during a test, as (to, subject, body)."""

    def to(self, address):
        return [mail for mail in self if mail[0] == address]


@pytest.fixture
def mailbox(test_app, monkeypatch):
    """The product's MailService, replaced by one that keeps what it is
    asked to send instead of reaching an SMTP server."""
    sent = Mailbox()

    class KeepingMailService:
        def send(self, to, subject, body, reply_to=None):
            sent.append((to, subject, body))
            return True

    monkeypatch.setitem(test_app.splent_services, "MailService", KeepingMailService)
    return sent
