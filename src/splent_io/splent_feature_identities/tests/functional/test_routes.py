"""
Functional tests for splent_feature_identities: the identities page and
the disconnect endpoint the edit-profile modal posts to.
"""

from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities.services import IdentitiesService
from splent_io.splent_feature_profile.repositories import UserProfileRepository

EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


def _login(test_client, email=EMAIL):
    with test_client.application.app_context():
        user = UserRepository().create(email=email, password=PASSWORD, active=True)
        UserProfileRepository().create(user_id=user.id, name="Ada", surname="Lovelace")
        IdentitiesService().add_identity(user.id, "orcid", "0000-0002-1111-2222")
        user_id = user.id
    test_client.post("/login", data={"email": email, "password": PASSWORD})
    return user_id


def test_identities_page_requires_login(test_client):
    response = test_client.get("/account/identities")
    assert response.status_code == 302
    assert "/login" in response.location


def test_identities_page_lists_the_email_and_linked_accounts(test_client):
    _login(test_client)

    response = test_client.get("/account/identities")

    assert response.status_code == 200
    assert b"Connected Identities" in response.data
    assert EMAIL.encode() in response.data
    assert b"0000-0002-1111-2222" in response.data


def test_disconnect_unlinks_and_returns_to_the_profile(test_client):
    user_id = _login(test_client)

    response = test_client.post("/account/disconnect/orcid/0000-0002-1111-2222")

    assert response.status_code == 302
    assert response.location.endswith("/profile/edit")
    with test_client.application.app_context():
        assert IdentitiesService().identities_of(user_id) == []


def test_disconnect_of_an_unknown_identity_changes_nothing(test_client):
    user_id = _login(test_client)

    test_client.post("/account/disconnect/github/999")

    with test_client.application.app_context():
        assert len(IdentitiesService().identities_of(user_id)) == 1


def test_edit_profile_carries_the_disconnect_modal(test_client):
    _login(test_client)

    response = test_client.get("/profile/edit")

    assert b'id="disconnectModal"' in response.data


def test_identities_page_names_the_provider_and_links_to_its_account(
    test_client, fake_oauth
):
    user_id = _login(test_client)
    with test_client.application.app_context():
        IdentitiesService().add_identity(user_id, "acme", "acme-7", "ada")

    html = test_client.get("/account/identities").get_data(as_text=True)

    assert "Acme ID" in html
    assert 'href="https://acme.example/acme-7"' in html
    assert ">ada</a>" in html


def test_disconnect_names_the_provider_as_people_know_it(test_client, fake_oauth):
    user_id = _login(test_client)
    with test_client.application.app_context():
        IdentitiesService().add_identity(user_id, "acme", "acme-7")

    test_client.post("/account/disconnect/acme/acme-7")

    with test_client.session_transaction() as sess:
        flashes = [tuple(flash) for flash in sess.get("_flashes", [])]
    assert ("success", "Disconnected Acme ID.") in flashes
