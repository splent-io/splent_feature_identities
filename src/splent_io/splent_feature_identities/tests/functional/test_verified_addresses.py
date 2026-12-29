"""An account opened through a provider is verified only when something
proved the address: the provider, or the link identities mails.

Accounts used to be opened active whatever the address, so an ORCID sign-in
with a typed address made an account that looked as confirmed as any
other. auth 1.22 records whether an address was proved (email_verified_at)
apart from whether the account may sign in, and identities tells it on
create_user with email_verified.
"""

import time

import pytest

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities import flow

PAGE = "/account/complete-signup"
EMAIL = "ada@example.com"

pytestmark = pytest.mark.skipif(
    not hasattr(User, "email_verified_at"),
    reason="auth before 1.22 does not record a verified address",
)


def _waiting(test_client, email=None):
    with test_client.session_transaction() as sess:
        sess[flow.PENDING] = {
            "provider": "acme",
            "provider_id": "acme-1",
            "username": "ada",
            "email": email,
            "details": {"name": "Ada"},
            "next": None,
            "at": time.time(),
        }


def _account(test_app, email):
    with test_app.app_context():
        return UserRepository().find_by_email(email)


@pytest.mark.opens_accounts
def test_an_address_the_provider_verified_opens_a_verified_account(
    test_client, test_app, fake_oauth, mailbox
):
    _waiting(test_client, email=EMAIL)

    test_client.post(PAGE, data={"name": "Ada", "surname": "Lovelace"})

    user = _account(test_app, EMAIL)
    assert user.email_verified_at is not None
    assert user.active is True


@pytest.mark.opens_accounts
def test_a_typed_address_where_nothing_confirms_opens_an_unverified_account(
    test_client, test_app, fake_oauth, mailbox, monkeypatch
):
    """A product without confirmemail opens the account with the typed
    address, as its sign-up form would, and records it as unverified."""
    monkeypatch.delitem(test_app.splent_services, "ConfirmemailService", raising=False)
    monkeypatch.setitem(test_app.config, "AUTH_REQUIRE_VERIFIED_EMAIL", None)
    _waiting(test_client)

    test_client.post(PAGE, data={"email": EMAIL, "name": "Ada", "surname": "L"})

    user = _account(test_app, EMAIL)
    assert user is not None
    assert user.email_verified_at is None
    # Nothing could confirm it here, so it signs in all the same.
    assert user.active is True


@pytest.mark.opens_accounts
def test_where_unverified_accounts_are_kept_out_a_typed_address_opens_nothing(
    test_client, test_app, fake_oauth, mailbox, monkeypatch
):
    """Without confirmemail but with AUTH_REQUIRE_VERIFIED_EMAIL on, the
    account is made, unverified, and cannot sign in until an administrator
    vouches for it; the flow does not sign it in."""
    monkeypatch.delitem(test_app.splent_services, "ConfirmemailService", raising=False)
    monkeypatch.setitem(test_app.config, "AUTH_REQUIRE_VERIFIED_EMAIL", True)
    _waiting(test_client)

    test_client.post(PAGE, data={"email": EMAIL, "name": "Ada", "surname": "L"})

    user = _account(test_app, EMAIL)
    assert user is not None and user.email_verified_at is None
    assert user.active is False
    with test_client.session_transaction() as sess:
        assert not sess.get("_user_id")


@pytest.mark.opens_accounts
def test_an_account_that_goes_takes_its_identities(
    test_client, test_app, fake_oauth, mailbox
):
    """external_identity points at the account, and its relationship
    removes the rows when the account is deleted, whoever deletes it."""
    from splent_io.splent_feature_auth.services import AuthenticationService
    from splent_io.splent_feature_identities.models import ExternalIdentity

    _waiting(test_client, email=EMAIL)
    test_client.post(PAGE, data={"name": "Ada", "surname": "Lovelace"})
    with test_app.app_context():
        user = UserRepository().find_by_email(EMAIL)
        user_id = user.id
        assert ExternalIdentity.query.filter_by(user_id=user_id).count() == 1
        # The profile is profile's to remove (its user-deleting listener, from
        # profile 1.7.1); gone here so only identities' rows are in question.
        from splent_io.splent_feature_profile.models import UserProfile
        from splent_framework.db import db

        UserProfile.query.filter_by(user_id=user_id).delete()
        db.session.commit()

        AuthenticationService().delete_account(db.session.get(User, user_id))

        assert ExternalIdentity.query.filter_by(user_id=user_id).count() == 0


@pytest.mark.opens_accounts
def test_the_login_hint_finds_the_account_as_the_login_does(
    test_client, test_app, fake_oauth, mailbox
):
    """By the canonical address: case folds, an accent is another address."""
    from splent_io.splent_feature_identities.services import IdentitiesService

    _waiting(test_client, email=EMAIL)
    test_client.post(PAGE, data={"name": "Ada", "surname": "Lovelace"})
    with test_app.app_context():
        service = IdentitiesService()
        assert service.sign_in_providers("ADA@example.com") == ["Acme ID"]
        assert service.sign_in_providers("áda@example.com") == []
