"""The hint under a wrong password on the login page.

An account opened through a provider (ORCID, GitHub) has no password its
owner knows, so this feature can say which provider to use instead of a
bare "Invalid credentials". It also tells whoever types an address that an
account exists for it, so it is off unless the product sets
EXTERNAL_LOGIN_PASSWORD_HINT.

Each test holds this feature's hint alone in auth's slot, whatever else the
product put there, and reads the page in English.
"""

import pytest

from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import register_template_hook
from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities.hooks import login_password_hint
from splent_io.splent_feature_identities.services import IdentitiesService

SLOT = "auth.login.error_hint"
EMAIL = "ada@example.com"
PASSWORD = "secret-123456"
HINT = 'class="login-password-hint'


@pytest.fixture(autouse=True)
def hint_alone(test_app, test_client, monkeypatch):
    monkeypatch.setattr(
        template_hooks,
        "_hooks",
        {
            name: list(callbacks)
            for name, callbacks in template_hooks._hooks.items()
            if name != SLOT
        },
    )
    register_template_hook(SLOT, login_password_hint)

    # English, the language these tests read, and Spanish, which the feature
    # ships, offered for the length of the test.
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    missing = [locale for locale in ("en", "es") if locale not in supported]
    if missing:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, *missing]
        )
    with test_client.session_transaction() as session:
        session["locale"] = "en"
    yield test_client


@pytest.fixture
def hint_on(test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "EXTERNAL_LOGIN_PASSWORD_HINT", True)


def _account(test_client, *providers, active=True):
    with test_client.application.app_context():
        user = UserRepository().create(email=EMAIL, password=PASSWORD, active=active)
        for number, provider in enumerate(providers):
            IdentitiesService().add_identity(user.id, provider, str(number))


def _login(test_client, email=EMAIL, password="wrong-password"):
    return test_client.post(
        "/login", data={"email": email, "password": password}
    ).get_data(as_text=True)


def test_no_hint_when_the_product_never_set_it(test_client, test_app, monkeypatch):
    monkeypatch.delitem(test_app.config, "EXTERNAL_LOGIN_PASSWORD_HINT", raising=False)
    _account(test_client, "orcid")

    page = _login(test_client)

    assert 'data-reason="credentials"' in page
    assert HINT not in page


def test_no_hint_when_the_setting_is_off(test_client, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "EXTERNAL_LOGIN_PASSWORD_HINT", False)
    _account(test_client, "orcid")

    page = _login(test_client)

    assert HINT not in page
    assert "signs in with ORCID" not in page


def test_with_the_setting_a_wrong_password_names_the_provider(test_client, hint_on):
    _account(test_client, "orcid")

    page = _login(test_client)

    assert HINT in page
    assert "This account signs in with ORCID" in page
    # Under the error, not in place of it.
    assert page.index('data-reason="credentials"') < page.index(HINT)


def test_the_hint_names_every_provider_of_the_account(test_client, hint_on, fake_oauth):
    _account(test_client, "zeta", "acme")

    page = _login(test_client)

    # By the name a provider registers with (acme's is "Acme ID"), and one
    # no feature registers any more by its key in capitals.
    assert "This account signs in with Acme ID or ZETA" in page


def test_no_hint_for_an_account_without_a_provider(test_client, hint_on):
    _account(test_client)

    assert HINT not in _login(test_client)


def test_no_hint_for_an_address_without_an_account(test_client, hint_on):
    _account(test_client, "orcid")

    assert HINT not in _login(test_client, email="nobody@example.com")


def test_no_hint_for_the_right_password_on_a_closed_account(test_client, hint_on):
    """auth tells a closed account why it cannot get in, and nothing else."""
    _account(test_client, "orcid", active=False)

    page = _login(test_client, password=PASSWORD)

    assert 'data-reason="inactive"' in page
    assert HINT not in page


def test_no_hint_on_the_login_page_before_anyone_tries(test_client, hint_on):
    _account(test_client, "orcid")

    assert HINT not in test_client.get("/login").get_data(as_text=True)


def test_the_hint_speaks_spanish(test_client, hint_on, fake_oauth):
    _account(test_client, "zeta", "acme")
    with test_client.session_transaction() as session:
        session["locale"] = "es"

    page = _login(test_client)

    assert "Esta cuenta inicia sesión con Acme ID o ZETA" in page
