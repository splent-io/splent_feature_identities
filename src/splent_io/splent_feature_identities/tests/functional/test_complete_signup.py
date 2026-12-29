"""/account/complete-signup: the last step of opening an account through a
provider.

The sign-in already happened (test_flow.py covers it): the session holds
the provider account waiting for its details, as the callback leaves it.
The provider is acme (conftest.py).
"""

import time

import pytest

from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_identities import flow
from splent_io.splent_feature_identities.services import (
    SIGNUP_BLUEPRINT,
    IdentitiesService,
)
from splent_io.splent_feature_profile.services import UserProfileService

PAGE = "/account/complete-signup"
EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


@pytest.fixture
def confirming(test_app):
    """Only where the product confirms addresses (D2)."""
    with test_app.app_context():
        if not email_confirmation_installed():
            pytest.skip("the product confirms no addresses")


def _waiting(test_client, email=None, next_url=None, **details):
    """The session after a sign-in with acme that would open an account."""
    with test_client.session_transaction() as sess:
        sess[flow.PENDING] = {
            "provider": "acme",
            "provider_id": "acme-1",
            "username": "ada",
            "email": email,
            "details": details or {"name": "Ada"},
            "next": next_url,
            "at": time.time(),
        }


def _flashes(test_client):
    with test_client.session_transaction() as sess:
        return [message for _category, message in sess.get("_flashes", [])]


def _signed_in(test_client):
    """The id of the account the session is signed in to, or None. auth
    1.22 keeps "<id>:<session version>", and earlier ones the bare id."""
    with test_client.session_transaction() as sess:
        signed = sess.get("_user_id")
    return str(signed).split(":", 1)[0] if signed else None


def _account_of(test_client, email):
    with test_client.application.app_context():
        users = UserRepository()
        return users.get_by_email(email, active=True) or users.get_by_email(
            email, active=False
        )


@pytest.mark.opens_accounts
def test_without_a_sign_in_waiting_the_page_sends_to_the_login(test_client, fake_oauth):
    response = test_client.get(PAGE)

    assert response.status_code == 302
    assert response.location.endswith("/login")
    assert _flashes(test_client) == ["That sign-in has expired. Please sign in again."]


@pytest.mark.opens_accounts
def test_a_sign_in_that_waited_too_long_has_expired(test_client, fake_oauth):
    _waiting(test_client)
    with test_client.session_transaction() as sess:
        sess[flow.PENDING]["at"] = time.time() - flow.PENDING_SECONDS - 1

    response = test_client.get(PAGE)

    assert response.location.endswith("/login")


@pytest.mark.opens_accounts
def test_the_page_asks_for_an_address_the_provider_did_not_verify(
    test_client, fake_oauth
):
    _waiting(test_client, name="Ada", surname="Lovelace")

    html = test_client.get(PAGE).get_data(as_text=True)

    assert 'name="email"' in html
    assert 'value="Ada"' in html and 'value="Lovelace"' in html
    assert "You signed in with Acme ID as ada" in html


@pytest.mark.opens_accounts
def test_the_page_uses_the_address_the_provider_verified(test_client, fake_oauth):
    _waiting(test_client, email=EMAIL)

    html = test_client.get(PAGE).get_data(as_text=True)

    assert 'name="email"' not in html
    assert f"Your account will use {EMAIL}, the address Acme ID verified" in html


@pytest.mark.opens_accounts
def test_a_verified_address_opens_the_account_and_signs_in(
    test_client, fake_oauth, mailbox
):
    _waiting(test_client, email=EMAIL, next_url="/team")

    response = test_client.post(PAGE, data={"name": "Ada", "surname": "Lovelace"})

    assert response.status_code == 302
    assert response.location.endswith("/team")
    user = _account_of(test_client, EMAIL)
    assert user.active is True
    assert _signed_in(test_client) == str(user.id)
    with test_client.application.app_context():
        assert IdentitiesService().identity_of(user.id, "acme").provider_id == "acme-1"
        profile = UserProfileService().get_by_user_id(user.id)
        assert (profile.name, profile.surname) == ("Ada", "Lovelace")
    with test_client.session_transaction() as sess:
        assert flow.PENDING not in sess


@pytest.mark.opens_accounts
def test_the_address_of_a_verified_sign_in_cannot_be_swapped(
    test_client, fake_oauth, mailbox
):
    """The account takes the address the provider verified, whatever the
    post carries."""
    _waiting(test_client, email=EMAIL)

    test_client.post(
        PAGE, data={"name": "Ada", "surname": "L", "email": "other@example.com"}
    )

    assert _account_of(test_client, EMAIL) is not None
    assert _account_of(test_client, "other@example.com") is None


@pytest.mark.opens_accounts
def test_a_typed_address_opens_nothing_until_its_link_is_followed(
    test_client, fake_oauth, mailbox, confirming
):
    _waiting(test_client)

    response = test_client.post(
        PAGE, data={"email": EMAIL, "name": "Ada", "surname": "Lovelace"}
    )

    assert response.location.endswith("/login")
    assert _account_of(test_client, EMAIL) is None
    assert _signed_in(test_client) is None
    with test_client.application.app_context():
        assert IdentitiesService().get_identity("acme", "acme-1") is None
    # identities' link, which names the provider account that asked for it.
    [(to, subject, body)] = mailbox
    assert to == EMAIL
    assert subject == "Confirm your address to open your account"
    assert "signed in with Acme ID as ada" in body
    assert "/account/complete-signup/" in body
    assert any("We sent a link to ada@example.com" in m for m in _flashes(test_client))
    with test_client.session_transaction() as sess:
        assert flow.PENDING not in sess


@pytest.mark.opens_accounts
def test_a_typed_address_with_an_account_is_answered_the_same(
    test_client, fake_oauth, mailbox, confirming
):
    """Whoever types an address learns nothing about it: the answer is the
    one a free address gets, and the holder gets the link that connects
    the provider account by mail instead."""
    # Eve types an address nobody has yet.
    _waiting(test_client)
    test_client.post(PAGE, data={"email": EMAIL, "name": "Eve", "surname": "X"})
    free = _flashes(test_client)
    mailbox.clear()
    with test_client.session_transaction() as sess:
        sess.pop("_flashes", None)

    # Ada opens her account, and Eve types her address again.
    with test_client.application.app_context():
        UserRepository().create(email=EMAIL, password=PASSWORD, active=True)
    _waiting(test_client)
    response = test_client.post(
        PAGE, data={"email": EMAIL, "name": "Eve", "surname": "X"}
    )

    assert response.location.endswith("/login")
    assert _flashes(test_client) == free
    with test_client.application.app_context():
        assert UserRepository().count() == 1
        assert IdentitiesService().get_identity("acme", "acme-1") is None
    [(to, subject, body)] = mailbox
    assert to == EMAIL
    assert "Connect Acme ID to your account" in subject
    assert "/account/complete-signup/" in body


@pytest.mark.opens_accounts
def test_a_verified_address_with_an_account_opens_nothing(
    test_client, fake_oauth, mailbox
):
    with test_client.application.app_context():
        UserRepository().create(email=EMAIL, password=PASSWORD, active=True)
    _waiting(test_client, email=EMAIL)

    response = test_client.post(PAGE, data={"name": "Ada", "surname": "L"})

    assert response.location.endswith("/login")
    assert _signed_in(test_client) is None
    [message] = _flashes(test_client)
    # The same words whoever holds the address.
    assert message.startswith("We could not open an account with these details.")
    assert EMAIL not in message
    with test_client.application.app_context():
        assert IdentitiesService().get_identity("acme", "acme-1") is None


@pytest.mark.opens_accounts
def test_missing_details_are_asked_again_and_nothing_is_opened(
    test_client, fake_oauth, mailbox
):
    _waiting(test_client)

    response = test_client.post(PAGE, data={"email": "not-an-address", "name": "Ada"})

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "is-invalid" in html
    with test_client.application.app_context():
        assert UserRepository().count() == 0


@pytest.mark.opens_accounts
def test_a_name_too_long_for_its_column_is_refused_by_the_form(
    test_client, fake_oauth, mailbox
):
    _waiting(test_client, email=EMAIL)

    response = test_client.post(PAGE, data={"name": "A" * 101, "surname": "L"})

    assert response.status_code == 200
    with test_client.application.app_context():
        assert UserRepository().count() == 0


def test_a_product_without_signup_opens_no_account_here_either(
    test_client, test_app, fake_oauth, monkeypatch
):
    monkeypatch.delitem(test_app.blueprints, SIGNUP_BLUEPRINT, raising=False)
    _waiting(test_client, email=EMAIL)

    response = test_client.post(PAGE, data={"name": "Ada", "surname": "L"})

    assert response.location.endswith("/login")
    with test_client.application.app_context():
        assert UserRepository().count() == 0


@pytest.mark.opens_accounts
def test_someone_signed_in_meanwhile_has_no_account_to_open(
    test_client, fake_oauth, mailbox
):
    with test_client.application.app_context():
        UserRepository().create(
            email="grace@example.com", password=PASSWORD, active=True
        )
    test_client.post(
        "/login", data={"email": "grace@example.com", "password": PASSWORD}
    )
    _waiting(test_client, email=EMAIL)

    response = test_client.get(PAGE)

    assert response.status_code == 302
    assert _account_of(test_client, EMAIL) is None


@pytest.mark.opens_accounts
def test_the_last_step_speaks_spanish(test_client, test_app, fake_oauth, monkeypatch):
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    if "es" not in supported:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "es"]
        )
    _waiting(test_client)
    with test_client.session_transaction() as sess:
        sess["locale"] = "es"

    html = test_client.get(PAGE).get_data(as_text=True)

    assert "Crea tu cuenta" in html
    assert "Has iniciado sesión con Acme ID como ada" in html
