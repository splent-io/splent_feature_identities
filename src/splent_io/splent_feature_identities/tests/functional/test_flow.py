"""The one OAuth round trip, with a provider that never leaves the process.

The provider is acme (conftest.py): registered for the test, configured,
and with an OAuth client whose token exchange and account the test
chooses. A provider feature mounts begin_sign_in, begin_connect and finish
on its own URLs; acme has none, so these tests call them inside a request
to the product, the way those routes do.
"""

import time

import pytest
from flask import get_flashed_messages, session
from flask_login import current_user, login_user
from werkzeug.exceptions import NotFound

from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities import flow
from splent_io.splent_feature_identities.oauth import ProviderAccount, ProviderError
from splent_io.splent_feature_identities.services import (
    SIGNUP_BLUEPRINT,
    IdentitiesService,
)
from splent_io.splent_feature_profile.repositories import UserProfileRepository

EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


@pytest.fixture
def request_to(test_app, test_client):
    """A request to the product, with a clean database, in which the flow
    runs as its provider's route would run it."""

    def make(path="/acme/authorize?code=x&state=y"):
        return test_app.test_request_context(path)

    return make


@pytest.fixture
def without_signup(test_app, monkeypatch):
    monkeypatch.delitem(test_app.blueprints, SIGNUP_BLUEPRINT, raising=False)


def _account(active=True, email=EMAIL):
    user = UserRepository().create(email=email, password=PASSWORD, active=active)
    UserProfileRepository().create(user_id=user.id, name="Ada", surname="Lovelace")
    return user


def _flashes():
    return get_flashed_messages()


# --- going to the provider -------------------------------------------------


def test_signing_in_goes_to_the_provider_with_its_callback(fake_oauth, request_to):
    with request_to("/acme/login?next=/team"):
        response = flow.begin_sign_in("acme")

        assert response.status_code == 302
        assert response.location == "https://acme.example/authorize"
        assert session[flow.ROUND_TRIP] == {
            "provider": "acme",
            "mode": "sign_in",
            "next": "/team",
        }
    assert fake_oauth.redirected_to.endswith("/account/identities")


def test_signing_in_drops_a_destination_off_the_site(fake_oauth, request_to):
    with request_to("/acme/login?next=https://evil.example/"):
        flow.begin_sign_in("acme")

        assert session[flow.ROUND_TRIP]["next"] is None


def test_the_callback_is_built_on_the_public_address(
    fake_oauth, request_to, test_app, monkeypatch
):
    monkeypatch.setitem(
        test_app.config, "OAUTH_REDIRECT_BASE_URL", "https://hub.example"
    )

    with request_to("/acme/login"):
        flow.begin_sign_in("acme")

    assert fake_oauth.redirected_to == "https://hub.example/account/identities"


def test_a_provider_without_credentials_is_not_available(
    fake_oauth, request_to, test_app, monkeypatch
):
    monkeypatch.setitem(test_app.config, "ACME_CLIENT_SECRET", "")

    with request_to("/acme/login"):
        response = flow.begin_sign_in("acme")

        assert response.location.endswith("/login")
        assert flow.ROUND_TRIP not in session
        assert _flashes() == ["Signing in with Acme ID is not available here."]


def test_an_unknown_provider_is_not_found(request_to):
    with request_to("/nobody/login"):
        with pytest.raises(NotFound):
            flow.begin_sign_in("nobody")


# --- coming back: signing in --------------------------------------------------


def _back(state=None):
    """The provider's callback, after a round trip that saved ``state``."""
    if state is not None:
        session[flow.ROUND_TRIP] = {"provider": "acme", **state}
    return flow.finish("acme")


def test_a_linked_provider_account_signs_in_to_its_account(fake_oauth, request_to):
    with request_to():
        user = _account()
        IdentitiesService().add_identity(user.id, "acme", "acme-1", "old-name")

        response = _back({"mode": "sign_in", "next": "/team"})

        assert response.location.endswith("/team")
        assert current_user.id == user.id
        assert _flashes() == ["Signed in with Acme ID."]
        assert flow.ROUND_TRIP not in session
        # The name the provider account goes by now.
        assert (
            IdentitiesService().identity_of(user.id, "acme").provider_username == "ada"
        )


def test_an_account_that_is_not_active_is_not_signed_in(fake_oauth, request_to):
    with request_to():
        user = _account(active=False)
        IdentitiesService().add_identity(user.id, "acme", "acme-1")

        response = _back({"mode": "sign_in", "next": None})

        assert response.location.endswith("/login")
        assert not current_user.is_authenticated
        [message] = _flashes()
        assert "not active" in message


@pytest.mark.opens_accounts
def test_an_unlinked_provider_account_starts_a_new_account(fake_oauth, request_to):
    with request_to():
        response = _back({"mode": "sign_in", "next": "/team"})

        assert response.location.endswith("/account/complete-signup")
        assert not current_user.is_authenticated
        pending = session[flow.PENDING]
        assert pending["provider"] == "acme"
        assert pending["provider_id"] == "acme-1"
        assert pending["details"] == {"name": "Ada"}
        assert pending["next"] == "/team"
        # Nothing exists until the person sends the last step.
        assert UserRepository().count() == 0


def test_a_product_without_signup_opens_no_account(
    fake_oauth, request_to, without_signup
):
    with request_to():
        response = _back({"mode": "sign_in", "next": None})

        assert response.location.endswith("/login")
        assert flow.PENDING not in session
        [message] = _flashes()
        assert "Ask an administrator for access" in message
        assert "Acme ID" in message


def test_a_product_without_signup_still_signs_in_a_linked_account(
    fake_oauth, request_to, without_signup
):
    with request_to():
        user = _account()
        IdentitiesService().add_identity(user.id, "acme", "acme-1")

        _back({"mode": "sign_in", "next": None})

        assert current_user.id == user.id


def test_signing_in_while_signed_in_never_links_by_accident(fake_oauth, request_to):
    with request_to():
        user = _account()
        login_user(user)

        response = _back({"mode": "sign_in", "next": None})

        assert response.location.endswith("/profile/edit")
        assert IdentitiesService().identities_of(user.id) == []
        [message] = _flashes()
        assert "connect Acme ID from your profile" in message


def test_a_callback_the_provider_does_not_confirm_signs_nobody_in(
    fake_oauth, request_to
):
    """A forged or replayed callback: the token exchange fails."""
    fake_oauth.token_error = ValueError("mismatching_state")
    with request_to():
        user = _account()
        IdentitiesService().add_identity(user.id, "acme", "acme-1")

        response = _back({"mode": "sign_in", "next": None})

        assert response.location.endswith("/login")
        assert not current_user.is_authenticated
        assert _flashes() == ["Acme ID did not confirm the sign-in. Please try again."]


def test_a_provider_that_cannot_say_who_signed_in_is_told(fake_oauth, request_to):
    fake_oauth.account = ProviderError("Acme ID is rate limiting requests.")
    with request_to():
        response = _back({"mode": "sign_in", "next": None})

        assert response.location.endswith("/login")
        assert _flashes() == ["Acme ID is rate limiting requests."]


@pytest.mark.parametrize(
    "answer",
    [RuntimeError("boom"), ProviderAccount(provider_id=""), {"id": 1}],
    ids=["an error", "no id", "not an account"],
)
def test_a_broken_answer_signs_nobody_in(fake_oauth, request_to, answer):
    fake_oauth.account = answer
    with request_to():
        response = _back({"mode": "sign_in", "next": None})

        assert response.location.endswith("/login")
        assert flow.PENDING not in session
        assert _flashes() == ["Acme ID did not say who you are. Please try again."]


def test_a_round_trip_of_another_provider_counts_for_nothing(fake_oauth, request_to):
    with request_to():
        user = _account()
        login_user(user)
        session[flow.ROUND_TRIP] = {
            "provider": "zeta",
            "mode": "connect",
            "user_id": user.id,
        }

        flow.finish("acme")

        # Taken as a sign-in, which never links.
        assert IdentitiesService().identities_of(user.id) == []


# --- coming back: connecting ----------------------------------------------


def test_connecting_links_the_provider_account(fake_oauth, request_to):
    with request_to("/account/connect/acme"):
        user = _account()
        login_user(user)
        flow.begin_connect("acme")
        assert session[flow.ROUND_TRIP] == {
            "provider": "acme",
            "mode": "connect",
            "user_id": user.id,
        }

        response = flow.finish("acme")

        assert response.location.endswith("/profile/edit")
        assert IdentitiesService().identity_of(user.id, "acme").provider_id == "acme-1"
        assert _flashes() == ["Acme ID is connected to your account."]


def test_a_connect_finished_by_someone_else_is_refused(fake_oauth, request_to):
    with request_to():
        started_by = _account()
        other = _account(email="other@example.com")
        login_user(other)

        response = _back({"mode": "connect", "user_id": started_by.id})

        assert response.location.endswith("/login")
        assert IdentitiesService().identities_of(other.id) == []
        assert IdentitiesService().identities_of(started_by.id) == []


def test_connecting_an_account_linked_elsewhere_is_refused(fake_oauth, request_to):
    with request_to():
        owner = _account()
        IdentitiesService().add_identity(owner.id, "acme", "acme-1")
        other = _account(email="other@example.com")
        login_user(other)

        response = _back({"mode": "connect", "user_id": other.id})

        assert response.location.endswith("/profile/edit")
        assert IdentitiesService().identities_of(other.id) == []
        [message] = _flashes()
        assert "already connected to another account" in message


# --- the account waiting for its details ----------------------------------------


@pytest.mark.opens_accounts
def test_a_pending_account_waits_a_quarter_of_an_hour(fake_oauth, request_to):
    with request_to():
        _back({"mode": "sign_in", "next": None})
        provider, account, next_url = flow.pending()
        assert provider is fake_oauth.provider
        assert account.provider_id == "acme-1"

        session[flow.PENDING]["at"] = time.time() - flow.PENDING_SECONDS - 1

        assert flow.pending() is None
        assert flow.PENDING not in session
