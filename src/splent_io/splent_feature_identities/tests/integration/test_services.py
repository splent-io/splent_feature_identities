"""IdentitiesService against a real database: the rules every provider
relies on (who owns an identity, one per provider and account, linking,
opening an account, unlinking)."""

from types import SimpleNamespace

import pytest
from splent_framework.db import db

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_auth.signals import user_registered
from splent_io.splent_feature_identities.oauth import ProviderAccount
from splent_io.splent_feature_identities.services import (
    EmailTaken,
    IdentitiesService,
    IdentityTaken,
)
from splent_io.splent_feature_identities.signals import identity_disconnected
from splent_io.splent_feature_profile.services import UserProfileService

EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


def _user(email=EMAIL):
    return UserRepository().create(email=email, password=PASSWORD, active=True)


class _Form:
    """What open_account reads from the form the person sent: its data and
    the address field."""

    def __init__(self, email=None, **fields):
        self.data = {"email": email, "submit": True, "csrf_token": "x", **fields}
        self.email = SimpleNamespace(data=email)


@pytest.fixture
def heard(test_app):
    """What every listener of user-registered was told."""
    received = []

    def listener(sender, user, **kwargs):
        received.append({"user": user, **kwargs})

    user_registered.connect(listener)
    yield received
    user_registered.disconnect(listener)


def test_linked_user_resolves_the_owner_of_an_identity(clean_database):
    user = _user()
    service = IdentitiesService()
    service.add_identity(user.id, "orcid", "0000-0002-1111-2222")

    assert service.linked_user("orcid", "0000-0002-1111-2222").id == user.id
    assert service.linked_user("orcid", "0000-0000-0000-0000") is None
    assert service.linked_user("github", "0000-0002-1111-2222") is None


def test_provider_ids_are_compared_as_strings(clean_database):
    user = _user()
    service = IdentitiesService()
    service.add_identity(user.id, "github", 424242)

    assert service.get_identity("github", 424242) is not None
    assert service.get_identity("github", "424242") is not None


def test_identity_of_is_the_accounts_one_identity_on_a_provider(clean_database):
    user = _user()
    service = IdentitiesService()
    service.add_identity(user.id, "github", 7, provider_username="ada")

    assert service.identity_of(user.id, "github").provider_username == "ada"
    assert service.identity_of(user.id, "orcid") is None


def test_an_account_links_one_account_of_each_provider(clean_database):
    from sqlalchemy.exc import IntegrityError

    user = _user()
    service = IdentitiesService()
    service.add_identity(user.id, "github", 1)

    with pytest.raises(IntegrityError):
        service.add_identity(user.id, "github", 2)
    db.session.rollback()
    service.add_identity(user.id, "orcid", "0000-0002-1825-0097")
    assert len(service.identities_of(user.id)) == 2


def test_refresh_username_follows_a_renamed_account(clean_database):
    user = _user()
    service = IdentitiesService()
    identity = service.add_identity(user.id, "github", 1, provider_username="old")

    service.refresh_username(identity, "new")
    service.refresh_username(identity, None)

    assert service.identity_of(user.id, "github").provider_username == "new"


def test_disconnect_removes_the_identity_and_announces_it(clean_database):
    user = _user()
    service = IdentitiesService()
    service.add_identity(user.id, "orcid", "0000-0002-1111-2222")
    received = []

    def listener(sender, **kwargs):
        received.append(kwargs)

    identity_disconnected.connect(listener)
    try:
        assert service.disconnect(user, "orcid", "0000-0002-1111-2222") is True
    finally:
        identity_disconnected.disconnect(listener)

    assert service.identities_of(user.id) == []
    assert received == [
        {"user": user, "provider": "orcid", "provider_id": "0000-0002-1111-2222"}
    ]


def test_disconnect_refuses_someone_elses_identity(clean_database):
    owner = _user()
    other = _user("other@example.com")
    service = IdentitiesService()
    service.add_identity(owner.id, "github", 1)

    assert service.disconnect(other, "github", 1) is False
    assert len(service.identities_of(owner.id)) == 1


def test_login_hint_names_the_providers_of_an_oauth_account(clean_database, fake_oauth):
    user = _user()
    service = IdentitiesService()

    assert service.sign_in_providers(EMAIL) == []
    assert service.login_hint(EMAIL) is None
    service.add_identity(user.id, fake_oauth.provider.name, "x")
    service.add_identity(user.id, "zeta", 2)

    # By the name a registered provider gives itself, and a provider no
    # feature registers any more by its key in capitals.
    assert service.sign_in_providers(EMAIL) == [fake_oauth.provider.label, "ZETA"]
    hint = service.login_hint(EMAIL)
    assert fake_oauth.provider.label in hint and "ZETA" in hint
    assert service.login_hint("nobody@example.com") is None
    assert service.login_hint(None) is None


def test_login_hint_ignores_spaces_around_the_typed_address(clean_database):
    user = _user()
    IdentitiesService().add_identity(user.id, "zeta", "x")

    assert IdentitiesService().sign_in_providers(f"  {EMAIL} ") == ["ZETA"]


# --- linking from inside an account --------------------------------------


def test_link_adds_the_provider_account_to_the_signed_in_user(
    clean_database, fake_oauth
):
    user = _user()
    account = ProviderAccount(provider_id="acme-1", username="ada", email=EMAIL)

    assert IdentitiesService().link(user, fake_oauth.provider, account) is None

    identity = IdentitiesService().identity_of(user.id, fake_oauth.provider.name)
    assert identity.provider_id == "acme-1"
    assert identity.provider_username == "ada"
    # The provider verified the account's own address: that is kept as proof.
    assert identity.provider_email_verified == EMAIL


def test_link_keeps_no_proof_of_an_address_that_is_not_the_accounts(
    clean_database, fake_oauth
):
    user = _user()
    account = ProviderAccount(provider_id="acme-1", email="elsewhere@example.com")

    IdentitiesService().link(user, fake_oauth.provider, account)

    assert (
        IdentitiesService()
        .identity_of(user.id, fake_oauth.provider.name)
        .provider_email_verified
        is None
    )


def test_linking_twice_is_not_an_error(clean_database, fake_oauth):
    user = _user()
    account = ProviderAccount(provider_id="acme-1")
    service = IdentitiesService()

    assert service.link(user, fake_oauth.provider, account) is None
    assert service.link(user, fake_oauth.provider, account) is None
    assert len(service.identities_of(user.id)) == 1


def test_a_provider_account_linked_to_another_account_is_refused(
    clean_database, fake_oauth
):
    owner, other = _user(), _user("other@example.com")
    account = ProviderAccount(provider_id="acme-1")
    service = IdentitiesService()
    service.link(owner, fake_oauth.provider, account)

    error = service.link(other, fake_oauth.provider, account)

    assert "already connected to another account" in error
    assert service.identities_of(other.id) == []


def test_a_second_account_of_the_same_provider_is_refused(clean_database, fake_oauth):
    user = _user()
    service = IdentitiesService()
    service.link(user, fake_oauth.provider, ProviderAccount(provider_id="acme-1"))

    error = service.link(
        user, fake_oauth.provider, ProviderAccount(provider_id="acme-2")
    )

    assert "Disconnect that one first" in error
    assert (
        service.identity_of(user.id, fake_oauth.provider.name).provider_id == "acme-1"
    )


# --- opening an account ---------------------------------------------------


def test_a_verified_address_opens_an_active_account_through_auth(
    clean_database, fake_oauth, heard, mailbox
):
    account = ProviderAccount(provider_id="acme-1", username="ada", email=EMAIL)

    user = IdentitiesService().open_account(
        fake_oauth.provider, account, _Form(name="Ada", surname="Lovelace")
    )

    assert user.active is True
    assert user.email == EMAIL
    assert user.role == "user"
    identity = IdentitiesService().identity_of(user.id, fake_oauth.provider.name)
    assert identity.provider_id == "acme-1"
    assert identity.provider_email_verified == EMAIL
    # Opened by auth's create_user, so every listener heard of it, with
    # where it came from and whether its address is verified.
    [event] = heard
    assert event["user"].id == user.id
    assert event["provider"] == fake_oauth.provider.name
    assert event["email_verified"] is True
    assert event["name"] == "Ada" and event["surname"] == "Lovelace"
    for plumbing in ("email", "password", "submit", "csrf_token", "active", "role"):
        assert plumbing not in event


def test_a_typed_address_opens_an_account_that_is_not_verified(
    clean_database, fake_oauth, heard, mailbox
):
    account = ProviderAccount(provider_id="acme-1", username="ada")

    user = IdentitiesService().open_account(
        fake_oauth.provider, account, _Form(email=f" {EMAIL} ", name="Ada", surname="L")
    )

    assert user.email == EMAIL
    assert heard[0]["email_verified"] is False
    # auth decides: when the product confirms addresses the account waits,
    # inactive, for the link the confirmation feature sends.
    assert user.active is (not email_confirmation_installed())
    assert (
        IdentitiesService()
        .identity_of(user.id, fake_oauth.provider.name)
        .provider_email_verified
        is None
    )


def test_a_typed_address_confirmed_through_the_link_opens_an_active_account(
    clean_database, fake_oauth, heard, mailbox
):
    account = ProviderAccount(provider_id="acme-1", username="ada")

    user = IdentitiesService().open_account(
        fake_oauth.provider,
        account,
        _Form(email=EMAIL, name="Ada", surname="L"),
        confirmed=True,
    )

    assert user.active is True
    assert heard[0]["email_verified"] is True
    # The provider verified nothing, so it keeps no proof.
    assert (
        IdentitiesService()
        .identity_of(user.id, fake_oauth.provider.name)
        .provider_email_verified
        is None
    )


def test_the_new_accounts_profile_gets_the_fields_of_the_form(
    clean_database, fake_oauth, mailbox
):
    account = ProviderAccount(provider_id="acme-1", email=EMAIL)

    user = IdentitiesService().open_account(
        fake_oauth.provider, account, _Form(name="Ada", surname="Lovelace")
    )

    profile = UserProfileService().get_by_user_id(user.id)
    assert (profile.name, profile.surname) == ("Ada", "Lovelace")


def test_an_address_another_account_has_opens_nothing(
    clean_database, fake_oauth, heard, mailbox
):
    _user()
    account = ProviderAccount(provider_id="acme-1")

    with pytest.raises(EmailTaken):
        IdentitiesService().open_account(
            fake_oauth.provider, account, _Form(email=EMAIL, name="A", surname="B")
        )

    assert User.query.count() == 1
    assert heard == []
    assert IdentitiesService().get_identity(fake_oauth.provider.name, "acme-1") is None


def test_a_provider_account_linked_meanwhile_opens_nothing(
    clean_database, fake_oauth, heard, mailbox
):
    IdentitiesService().add_identity(_user().id, fake_oauth.provider.name, "acme-1")
    account = ProviderAccount(provider_id="acme-1", email="new@example.com")

    with pytest.raises(IdentityTaken):
        IdentitiesService().open_account(
            fake_oauth.provider, account, _Form(name="A", surname="B")
        )

    assert User.query.count() == 1
    assert heard == []


def test_the_holder_of_an_address_is_told_someone_used_it(
    test_app, clean_database, fake_oauth, mailbox
):
    with test_app.test_request_context():
        sent = IdentitiesService().warn_address_holder(EMAIL, fake_oauth.provider)

    assert sent is True
    [(to, subject, body)] = mailbox
    assert to == EMAIL
    assert "Someone tried to open an account" in subject
    assert fake_oauth.provider.label in body


def test_the_signup_link_goes_to_an_address_without_an_account(
    test_app, clean_database, fake_oauth, mailbox
):
    account = ProviderAccount(provider_id="acme-1", username="ada")

    with test_app.test_request_context():
        sent = IdentitiesService().mail_signup_link(
            EMAIL, fake_oauth.provider, account, "https://hub.example/x", hours=24
        )

    assert sent is True
    [(to, subject, body)] = mailbox
    assert to == EMAIL
    assert subject == "Confirm your address to open your account"
    assert "https://hub.example/x" in body
    assert f"signed in with {fake_oauth.provider.label} as ada" in body
    assert "24 hours" in body


def test_an_address_with_an_account_gets_no_link_but_the_warning(
    test_app, clean_database, fake_oauth, mailbox
):
    _user()
    account = ProviderAccount(provider_id="acme-1", username="eve")

    with test_app.test_request_context():
        IdentitiesService().mail_signup_link(
            EMAIL, fake_oauth.provider, account, "https://hub.example/x", hours=24
        )

    [(to, subject, body)] = mailbox
    assert "Someone tried to open an account" in subject
    assert "https://hub.example/x" not in body


def test_without_a_mail_service_the_holder_is_not_told(
    test_app, clean_database, fake_oauth, monkeypatch
):
    monkeypatch.delitem(test_app.splent_services, "MailService", raising=False)

    with test_app.test_request_context():
        assert (
            IdentitiesService().warn_address_holder(EMAIL, fake_oauth.provider) is False
        )
