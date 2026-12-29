"""The link mailed to an address typed on the last step of a new account.

Sending the last step mails it (test_complete_signup.py). Opening it shows a
button; pressing it confirms the address and goes to the provider once
more, and only the same provider account, back at the callback, opens the
account. The provider is
acme (conftest.py), which has no callback route of its own, so the callback
runs inside a request carrying the session the link left, as acme's route
would run it.
"""

import re
import time

import pytest
from flask import session
from flask_login import current_user
from itsdangerous import TimestampSigner, URLSafeTimedSerializer

from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_auth.signals import user_registered
from splent_io.splent_feature_identities import flow
from splent_io.splent_feature_identities.oauth import ProviderAccount
from splent_io.splent_feature_identities.services import IdentitiesService
from splent_io.splent_feature_profile.services import UserProfileService

PAGE = "/account/complete-signup"
EMAIL = "ada@example.com"
PASSWORD = "secret-123456"


@pytest.fixture(autouse=True)
def confirming(test_app):
    """Only where the product confirms addresses (D2)."""
    with test_app.app_context():
        if not email_confirmation_installed():
            pytest.skip("the product confirms no addresses")


@pytest.fixture
def heard(test_app):
    """What every listener of user-registered was told."""
    received = []

    def listener(sender, user, **kwargs):
        received.append({"user": user, **kwargs})

    user_registered.connect(listener)
    yield received
    user_registered.disconnect(listener)


def _send_last_step(test_client, provider_id="acme-1", next_url="/team", **form):
    """A sign-in with acme that would open an account, and its last step
    sent with a typed address."""
    with test_client.session_transaction() as sess:
        sess[flow.PENDING] = {
            "provider": "acme",
            "provider_id": provider_id,
            "username": "ada",
            "email": None,
            "details": {"name": "Ada"},
            "next": next_url,
            "at": time.time(),
        }
    data = {"email": EMAIL, "name": "Ada", "surname": "Lovelace", **form}
    return test_client.post(PAGE, data=data)


def _link(mailbox) -> str:
    """The path of the link in the last mail sent."""
    [path] = re.findall(
        r"https?://[^/\s]+(/account/complete-signup/\S+)", mailbox[-1][2]
    )
    return path


def _back_at_the_callback(test_client, test_app):
    """acme's callback, with the session the browser carries. Returns the
    response and who is signed in afterwards."""
    with test_client.session_transaction() as sess:
        carried = dict(sess)
    with test_app.test_request_context("/acme/authorize?code=x&state=y"):
        session.update(carried)
        response = flow.finish("acme")
        signed_in = current_user.id if current_user.is_authenticated else None
        left = {key: session.get(key) for key in (flow.CONFIRMED, flow.PENDING)}
    return response, signed_in, left


def _flashes(test_client):
    with test_client.session_transaction() as sess:
        return [message for _category, message in sess.get("_flashes", [])]


def _account_of(test_app, email):
    with test_app.app_context():
        users = UserRepository()
        return users.get_by_email(email, active=True) or users.get_by_email(
            email, active=False
        )


@pytest.mark.opens_accounts
def test_opening_the_link_shows_a_button_and_starts_nothing(
    test_client, test_app, fake_oauth, mailbox
):
    """A mail scanner that opens every link confirms nothing."""
    _send_last_step(test_client)

    page = test_client.get(_link(mailbox))

    assert page.status_code == 200
    assert b"data-confirm-signup" in page.data
    with test_client.session_transaction() as sess:
        assert flow.CONFIRMED not in sess
        assert flow.ROUND_TRIP not in sess
    # The token is in the address: it goes nowhere else.
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert "no-store" in page.headers["Cache-Control"]
    assert "script-src 'self'" in page.headers.getlist("Content-Security-Policy")[-1]


@pytest.mark.opens_accounts
def test_following_the_link_goes_to_the_provider_once_more(
    test_client, test_app, fake_oauth, mailbox
):
    _send_last_step(test_client)

    response = test_client.post(_link(mailbox))

    assert response.status_code == 302
    assert response.location == "https://acme.example/authorize"
    with test_client.session_transaction() as sess:
        assert sess[flow.CONFIRMED]["email"] == EMAIL
        assert sess[flow.CONFIRMED]["provider_id"] == "acme-1"
        assert sess[flow.ROUND_TRIP]["next"] == "/team"
    # Following the link proves the address, not who signed in.
    assert _account_of(test_app, EMAIL) is None


@pytest.mark.opens_accounts
def test_the_same_provider_account_back_opens_the_account_and_signs_in(
    test_client, test_app, fake_oauth, mailbox, heard
):
    _send_last_step(test_client)
    test_client.post(_link(mailbox))

    response, signed_in, left = _back_at_the_callback(test_client, test_app)

    assert response.location.endswith("/team")
    user = _account_of(test_app, EMAIL)
    assert user.active is True
    assert signed_in == user.id
    assert left == {flow.CONFIRMED: None, flow.PENDING: None}
    [event] = heard
    assert event["email_verified"] is True
    assert event["provider"] == "acme"
    with test_app.app_context():
        identity = IdentitiesService().identity_of(user.id, "acme")
        assert identity.provider_id == "acme-1"
        # Confirmed here, not by the provider.
        assert identity.provider_email_verified is None
        profile = UserProfileService().get_by_user_id(user.id)
        assert (profile.name, profile.surname) == ("Ada", "Lovelace")


@pytest.mark.opens_accounts
def test_another_provider_account_back_opens_nothing(
    test_client, test_app, fake_oauth, mailbox
):
    """The holder of an address someone else typed follows the link, and
    signs in with an acme account of their own."""
    _send_last_step(test_client)
    test_client.post(_link(mailbox))
    fake_oauth.account = ProviderAccount(provider_id="acme-2", username="grace")

    response, signed_in, left = _back_at_the_callback(test_client, test_app)

    assert response.location.endswith(PAGE)
    assert signed_in is None
    assert _account_of(test_app, EMAIL) is None
    # The link counted for that one sign-in only.
    assert left[flow.CONFIRMED] is None
    assert left[flow.PENDING]["provider_id"] == "acme-2"


def _existing_account(test_app, **fields):
    with test_app.app_context():
        return (
            UserRepository()
            .create(email=EMAIL, password=PASSWORD, active=True, **fields)
            .id
        )


@pytest.mark.opens_accounts
def test_the_link_to_a_taken_address_connects_its_account_and_signs_in(
    test_client, test_app, fake_oauth, mailbox
):
    user_id = _existing_account(test_app)
    _send_last_step(test_client)
    assert "Connect Acme ID to your account" in mailbox[-1][1]
    page = test_client.get(_link(mailbox))
    assert b"connected to your account" in page.data
    test_client.post(_link(mailbox))
    mailbox_before = len(mailbox)

    response, signed_in, left = _back_at_the_callback(test_client, test_app)

    assert response.location.endswith("/team")
    assert signed_in == user_id
    assert left[flow.CONFIRMED] is None
    with test_app.app_context():
        assert UserRepository().count() == 1
        identity = IdentitiesService().identity_of(user_id, "acme")
        assert identity.provider_id == "acme-1"
    # The owner hears of the new way in.
    assert len(mailbox) == mailbox_before + 1
    assert "connected to your account" in mailbox[-1][1]


@pytest.mark.opens_accounts
def test_another_provider_account_back_connects_nothing(
    test_client, test_app, fake_oauth, mailbox
):
    """The holder of the address follows a link someone else asked for, and
    signs in with an acme account of their own."""
    user_id = _existing_account(test_app)
    _send_last_step(test_client)
    test_client.post(_link(mailbox))
    fake_oauth.account = ProviderAccount(provider_id="acme-2", username="grace")

    _response, signed_in, _left = _back_at_the_callback(test_client, test_app)

    assert signed_in is None
    with test_app.app_context():
        assert IdentitiesService().identity_of(user_id, "acme") is None


@pytest.mark.opens_accounts
def test_an_account_that_must_reset_its_password_gets_no_link(
    test_client, test_app, fake_oauth, mailbox
):
    user_id = _existing_account(test_app, must_reset_password=True)

    _send_last_step(test_client)

    [(to, subject, body)] = mailbox
    assert to == EMAIL
    assert "Someone tried to open an account" in subject
    assert "/account/complete-signup/" not in body
    with test_app.app_context():
        assert IdentitiesService().identity_of(user_id, "acme") is None


@pytest.mark.opens_accounts
def test_a_second_sign_in_reads_the_same_whatever_the_address(
    test_client, test_app, fake_oauth, mailbox
):
    """Signing in again with the provider account that typed the address
    tells nothing about it: nothing was opened or linked either way."""
    _send_last_step(test_client)
    free, _signed_in, _left = _back_at_the_callback(test_client, test_app)

    with test_app.app_context():
        UserRepository().create(email=EMAIL, password=PASSWORD, active=True)
    _send_last_step(test_client)
    taken, _signed_in, _left = _back_at_the_callback(test_client, test_app)

    assert free.location == taken.location
    assert taken.location.endswith(PAGE)


@pytest.mark.opens_accounts
def test_an_address_taken_meanwhile_opens_nothing(
    test_client, test_app, fake_oauth, mailbox
):
    _send_last_step(test_client)
    test_client.post(_link(mailbox))
    with test_app.app_context():
        UserRepository().create(email=EMAIL, password=PASSWORD, active=True)

    response, signed_in, _left = _back_at_the_callback(test_client, test_app)

    assert "/login" in response.location
    assert signed_in is None
    with test_app.app_context():
        assert UserRepository().count() == 1
        assert IdentitiesService().get_identity("acme", "acme-1") is None


@pytest.mark.opens_accounts
def test_a_link_that_was_tampered_with_opens_nothing(
    test_client, test_app, fake_oauth, mailbox
):
    _send_last_step(test_client)
    path = _link(mailbox)

    opened = test_client.get(path[:-3] + "xyz")
    response = test_client.post(path[:-3] + "xyz")

    assert opened.location.endswith("/login")
    assert response.location.endswith("/login")
    assert (
        "That link has expired or is not valid. Sign in again to start over."
        in _flashes(test_client)
    )
    with test_client.session_transaction() as sess:
        assert flow.CONFIRMED not in sess


@pytest.mark.opens_accounts
def test_an_expired_link_opens_nothing(test_client, test_app, fake_oauth):
    class Yesterday(TimestampSigner):
        """Signs as a day and a minute ago."""

        def get_timestamp(self):
            return int(time.time()) - flow.SIGNUP_LINK_SECONDS - 60

    serializer = URLSafeTimedSerializer(
        test_app.config["SECRET_KEY"], salt=flow.SIGNUP_LINK_SALT, signer=Yesterday
    )
    token = serializer.dumps(
        {"provider": "acme", "provider_id": "acme-1", "email": EMAIL, "form": []}
    )

    response = test_client.get(f"{PAGE}/{token}")

    assert response.location.endswith("/login")
    with test_client.session_transaction() as sess:
        assert flow.CONFIRMED not in sess


@pytest.mark.opens_accounts
def test_a_link_back_too_late_at_the_provider_opens_nothing(
    test_client, test_app, fake_oauth, mailbox
):
    _send_last_step(test_client)
    test_client.post(_link(mailbox))
    with test_client.session_transaction() as sess:
        sess[flow.CONFIRMED]["at"] = time.time() - flow.PENDING_SECONDS - 1

    response, signed_in, _left = _back_at_the_callback(test_client, test_app)

    assert response.location.endswith(PAGE)
    assert _account_of(test_app, EMAIL) is None
