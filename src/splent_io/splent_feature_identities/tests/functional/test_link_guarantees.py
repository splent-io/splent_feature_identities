"""Linking and unlinking a provider account, with guarantees (ID-12).

Linking gives an account a new way in, so it asks for a recent sign-in, and
an account carried over from an older site confirms its address first. The
owner is mailed every link and unlink, and both are announced. The last way
an account signs in is never unlinked: an account a provider opened sets a
password of its own first. A re-authentication can be made with a provider
the account is connected to. The provider is acme (conftest.py).
"""

import time

import pytest
from flask import get_flashed_messages, session
from flask_login import current_user, login_user

from splent_framework.db import db
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_auth.reauth import SESSION_KEY
from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities import flow
from splent_io.splent_feature_identities.oauth import ProviderAccount
from splent_io.splent_feature_identities.services import (
    IdentitiesService,
    LastWayIn,
)
from splent_io.splent_feature_identities.signals import (
    identity_disconnected,
    identity_linked,
)
from splent_io.splent_feature_profile.repositories import UserProfileRepository

EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


@pytest.fixture
def request_to(test_app, test_client):
    def make(path="/acme/authorize?code=x&state=y"):
        return test_app.test_request_context(path)

    return make


@pytest.fixture
def heard():
    """What identity-linked and identity-disconnected said."""
    received = []

    def linked(sender, **kwargs):
        received.append(("linked", kwargs["provider"], kwargs["provider_id"]))

    def disconnected(sender, **kwargs):
        received.append(("disconnected", kwargs["provider"], kwargs["provider_id"]))

    identity_linked.connect(linked)
    identity_disconnected.connect(disconnected)
    yield received
    identity_linked.disconnect(linked)
    identity_disconnected.disconnect(disconnected)


def _account(email=EMAIL, **state):
    user = User(email=email, password=PASSWORD, **state)
    db.session.add(user)
    db.session.commit()
    UserProfileRepository().create(user_id=user.id, name="Ada", surname="Lovelace")
    return user


def _signed_in_long_ago():
    session[SESSION_KEY] = int(time.time()) - 24 * 3600


# ── Linking ──────────────────────────────────────────────────────────────────


def test_an_old_sign_in_proves_who_it_is_before_linking(fake_oauth, request_to):
    with request_to("/account/connect/acme"):
        login_user(_account())
        _signed_in_long_ago()

        response = flow.begin_connect("acme")

        assert response.status_code == 303
        assert "/account/reauthenticate?next=/account/connect/acme" in response.location
        assert flow.ROUND_TRIP not in session
    assert fake_oauth.redirected_to is None


def test_a_recent_sign_in_goes_to_the_provider(fake_oauth, request_to):
    with request_to("/account/connect/acme"):
        login_user(_account())

        response = flow.begin_connect("acme")

        assert response.location == "https://acme.example/authorize"


def test_an_account_carried_over_confirms_its_address_before_linking(
    fake_oauth, request_to
):
    with request_to("/account/connect/acme"):
        login_user(_account(account_origin="legacy_v2", email_verified_at=None))

        response = flow.begin_connect("acme")

        assert response.status_code == 303
        assert "/account/confirm-email" in response.location
        assert flow.ROUND_TRIP not in session


def test_a_link_is_mailed_and_announced(fake_oauth, request_to, mailbox, heard):
    with request_to("/account/connect/acme"):
        user = _account()
        login_user(user)
        flow.begin_connect("acme")

        flow.finish("acme")

        assert IdentitiesService().identity_of(user.id, "acme") is not None
    assert heard == [("linked", "acme", "acme-1")]
    [(to, subject, body)] = mailbox
    assert to == EMAIL
    assert "Acme ID" in subject
    assert "ada" in body


def test_the_callback_sends_its_code_nowhere(fake_oauth, request_to):
    with request_to():
        response = flow.finish("acme")

        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert "no-store" in response.headers["Cache-Control"]


# ── Unlinking ────────────────────────────────────────────────────────────────


def _linked(test_client, **state):
    """A signed-in account with an acme identity."""
    with test_client.application.app_context():
        user = _account(**state)
        IdentitiesService().add_identity(user.id, "acme", "acme-1", "ada")
        user_id = user.id
    with test_client.session_transaction() as sess:
        sess["_user_id"] = f"{user_id}:1"
        sess[SESSION_KEY] = int(time.time())
    return user_id


def test_an_unlink_is_mailed_and_announced(test_client, fake_oauth, mailbox, heard):
    user_id = _linked(test_client)

    response = test_client.post("/account/disconnect/acme/acme-1")

    assert response.location.endswith("/profile/edit")
    with test_client.application.app_context():
        assert IdentitiesService().identities_of(user_id) == []
    assert heard == [("disconnected", "acme", "acme-1")]
    [(to, subject, _body)] = mailbox
    assert (to, "Acme ID" in subject) == (EMAIL, True)


def test_the_last_way_in_is_never_unlinked(test_client, fake_oauth, mailbox, heard):
    user_id = _linked(test_client, has_usable_password=False)

    response = test_client.post("/account/disconnect/acme/acme-1")

    assert response.status_code == 302
    assert response.location.endswith("/account#password")
    with test_client.application.app_context():
        assert len(IdentitiesService().identities_of(user_id)) == 1
    assert heard == []
    assert mailbox == []


def test_the_page_offers_to_set_a_password_first(test_client, fake_oauth):
    _linked(test_client, has_usable_password=False)

    page = test_client.get("/account/identities").get_data(as_text=True)

    assert "data-set-password-first" in page
    assert "/account/disconnect/acme/acme-1" not in page


def test_another_provider_is_a_way_in_too(test_client, fake_oauth):
    user_id = _linked(test_client, has_usable_password=False)
    with test_client.application.app_context():
        IdentitiesService().add_identity(user_id, "orcid", "0000-0002-1111-2222")

    test_client.post("/account/disconnect/acme/acme-1")

    with test_client.application.app_context():
        [left] = IdentitiesService().identities_of(user_id)
        assert left.provider == "orcid"


def test_once_it_has_a_password_it_can_go(test_client, test_app, fake_oauth):
    user_id = _linked(test_client, has_usable_password=False)
    with test_app.app_context():
        user = db.session.get(User, user_id)
        with pytest.raises(LastWayIn):
            IdentitiesService().disconnect(user, "acme", "acme-1")
        user.set_password("now-my-own-password")
        db.session.commit()
        assert IdentitiesService().disconnect(user, "acme", "acme-1") is True


def test_an_account_carried_over_confirms_its_address_before_unlinking(
    test_client, fake_oauth
):
    user_id = _linked(test_client, account_origin="legacy_v2", email_verified_at=None)

    response = test_client.post("/account/disconnect/acme/acme-1")

    assert response.status_code == 303
    assert "/account/confirm-email" in response.location
    with test_client.application.app_context():
        assert len(IdentitiesService().identities_of(user_id)) == 1


# ── Proving who you are with a provider ─────────────────────────────────────


def test_the_reauthentication_page_offers_the_connected_providers(
    test_client, fake_oauth
):
    _linked(test_client, has_usable_password=False)

    page = test_client.get("/account/reauthenticate?next=/account").get_data(
        as_text=True
    )

    assert 'data-reauthenticate-with="acme"' in page
    assert 'name="next" value="/account"' in page


def test_the_linked_provider_account_proves_it(fake_oauth, request_to):
    with request_to("/account/reauthenticate/acme"):
        user = _account()
        IdentitiesService().add_identity(user.id, "acme", "acme-1")
        login_user(user)
        _signed_in_long_ago()
        flow.begin_reauth("acme", "/account/identities")
        assert session[flow.ROUND_TRIP]["mode"] == "reauth"

        response = flow.finish("acme")

        assert response.location.endswith("/account/identities")
        assert session[SESSION_KEY] > time.time() - 60
        assert current_user.id == user.id


def test_another_provider_account_proves_nothing(fake_oauth, request_to):
    with request_to("/account/reauthenticate/acme"):
        user = _account()
        IdentitiesService().add_identity(user.id, "acme", "acme-1")
        login_user(user)
        _signed_in_long_ago()
        flow.begin_reauth("acme", "/account/identities")
        fake_oauth.account = ProviderAccount(provider_id="acme-2", username="grace")

        response = flow.finish("acme")

        assert "/account/reauthenticate" in response.location
        assert session[SESSION_KEY] < time.time() - 3600
        [message] = get_flashed_messages()
        assert "not the one connected to yours" in message


def test_a_provider_the_account_is_not_connected_to_proves_nothing(
    fake_oauth, request_to
):
    with request_to("/account/reauthenticate/acme"):
        login_user(_account())

        response = flow.begin_reauth("acme", "/account")

        assert "/account/reauthenticate" in response.location
        assert flow.ROUND_TRIP not in session


# ── Accounts a provider opens ────────────────────────────────────────────────


@pytest.mark.opens_accounts
def test_an_account_a_provider_opens_has_no_usable_password(test_client, fake_oauth):
    with test_client.session_transaction() as sess:
        sess[flow.PENDING] = {
            "provider": "acme",
            "provider_id": "acme-1",
            "username": "ada",
            "email": EMAIL,
            "details": {"name": "Ada"},
            "next": None,
            "at": time.time(),
        }

    test_client.post(
        "/account/complete-signup", data={"name": "Ada", "surname": "Lovelace"}
    )

    with test_client.application.app_context():
        user = UserRepository().find_by_email(EMAIL)
        assert user.has_usable_password is False
        assert user.account_origin == "acme"
        assert user.email_verified_via == "acme"
