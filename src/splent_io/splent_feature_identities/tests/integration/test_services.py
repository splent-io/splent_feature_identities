"""IdentitiesService against a real database: the rules every provider
relies on (who owns an identity, whether an email is taken, unlinking)."""

from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities.services import IdentitiesService
from splent_io.splent_feature_identities.signals import identity_disconnected

EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


def _user(email=EMAIL):
    return UserRepository().create(email=email, password=PASSWORD, active=True)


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


def test_email_in_use_covers_accounts_and_other_identities(clean_database):
    user = _user()
    service = IdentitiesService()
    service.add_identity(user.id, "orcid", "x", email="typed@example.com")

    assert service.email_in_use(EMAIL)
    assert service.email_in_use("typed@example.com")
    assert not service.email_in_use("nobody@example.com")
    assert not service.email_in_use(None)


def test_inactive_accounts_still_claim_their_email(clean_database):
    UserRepository().create(email=EMAIL, password=PASSWORD, active=False)

    assert IdentitiesService().email_in_use(EMAIL)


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


def test_login_hint_names_the_providers_of_an_oauth_account(clean_database):
    user = _user()
    service = IdentitiesService()

    assert service.sign_in_providers(EMAIL) == []
    assert service.login_hint(EMAIL) is None
    service.add_identity(user.id, "orcid", "x")
    service.add_identity(user.id, "github", 2)

    # The names, whatever language the sentence around them is in.
    assert service.sign_in_providers(EMAIL) == ["GITHUB", "ORCID"]
    hint = service.login_hint(EMAIL)
    assert "GITHUB" in hint and "ORCID" in hint
    assert service.login_hint("nobody@example.com") is None
    assert service.login_hint(None) is None


def test_login_hint_ignores_spaces_around_the_typed_address(clean_database):
    user = _user()
    IdentitiesService().add_identity(user.id, "orcid", "x")

    assert IdentitiesService().sign_in_providers(f"  {EMAIL} ") == ["ORCID"]
