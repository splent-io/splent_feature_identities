"""The one OAuth round trip every sign-in provider goes through.

A provider feature mounts it on its own URLs, the ones registered with the
provider, so its callback address stays the same whatever the flow does::

    @orcid_bp.route("/orcid/login")
    def login():
        return begin_sign_in("orcid")

    @orcid_bp.route("/orcid/authorize")
    def authorize():
        return finish("orcid")

    @orcid_bp.route("/account/connect/orcid")
    @login_required
    def connect_orcid():
        return begin_connect("orcid")

finish() reads who signed in from the provider and then

- signs in to the account the provider account is linked to, when it is
  active;
- links it to the account that started a connect;
- or, when it is linked to nobody and the product opens accounts, sends the
  person to /account/complete-signup (routes.py), where the account is
  opened once they have checked the details the provider gave.

What the round trip needs between the two requests lives in the session
under ROUND_TRIP, and a new account waiting for its details under PENDING
for PENDING_SECONDS.
"""

import time

from flask import current_app, flash, redirect, request, session, url_for
from flask_babel import gettext as _
from flask_login import current_user, login_user
from werkzeug.exceptions import NotFound

from splent_io.splent_feature_auth.routes import landing_url, safe_next_url
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_identities.oauth import (
    ProviderAccount,
    ProviderError,
    callback_url,
    is_configured,
    oauth_client,
    oauth_provider,
)
from splent_io.splent_feature_identities.services import (
    AccountNotOpened,
    EmailTaken,
    IdentitiesService,
    IdentityTaken,
)

#: The round trip under way: the provider, sign_in or connect, and where to
#: go afterwards (sign-in) or who started it (connect).
ROUND_TRIP = "identities_oauth"
#: A new account waiting for its details on /account/complete-signup.
PENDING = "identities_pending"
#: How long the details form waits before the sign-in has to start over.
PENDING_SECONDS = 15 * 60


def begin_sign_in(name: str):
    """Send the visitor to the provider to sign in."""
    provider = _provider(name)
    next_url = safe_next_url(request.args.get("next"))
    return _to_provider(
        provider, {"mode": "sign_in", "next": next_url}, _login(next_url)
    )


def begin_connect(name: str):
    """Send the signed-in user to the provider to link an account of it."""
    provider = _provider(name)
    return _to_provider(
        provider,
        {"mode": "connect", "user_id": current_user.id},
        url_for("profile.edit_profile"),
    )


def finish(name: str):
    """The provider's callback: sign in, link, or start a new account."""
    provider = _provider(name)
    state = session.pop(ROUND_TRIP, None) or {}
    if state.get("provider") != provider.name:
        state = {}
    connect = state.get("mode") == "connect"
    next_url = safe_next_url(state.get("next"))
    back = url_for("profile.edit_profile") if connect else _login(next_url)

    if connect and (
        not current_user.is_authenticated or current_user.id != state.get("user_id")
    ):
        flash(
            _(
                "Sign in to connect %(provider)s to your account.",
                provider=provider.label,
            ),
            "danger",
        )
        return redirect(url_for("auth.login"))

    client = oauth_client(provider.name)
    try:
        token = client.authorize_access_token()
    except Exception as exc:
        current_app.logger.warning(
            "%s: the authorization could not be completed: %s", provider.label, exc
        )
        flash(
            _(
                "%(provider)s did not confirm the sign-in. Please try again.",
                provider=provider.label,
            ),
            "danger",
        )
        return redirect(back)

    try:
        account = provider.fetch_account(client, token)
    except ProviderError as err:
        flash(str(err), "danger")
        return redirect(back)
    except Exception:
        current_app.logger.exception("%s: reading the account failed", provider.label)
        account = None
    if not isinstance(account, ProviderAccount) or not account.provider_id:
        flash(
            _(
                "%(provider)s did not say who you are. Please try again.",
                provider=provider.label,
            ),
            "danger",
        )
        return redirect(back)

    service = IdentitiesService()
    if connect:
        error = service.link(current_user, provider, account)
        if error:
            flash(error, "danger")
        else:
            flash(
                _(
                    "%(provider)s is connected to your account.",
                    provider=provider.label,
                ),
                "success",
            )
        return redirect(url_for("profile.edit_profile"))

    identity = service.get_identity(provider.name, account.provider_id)
    user = service.linked_user(provider.name, account.provider_id)
    if user is not None:
        service.refresh_username(identity, account.username)
        return sign_in(user, provider, next_url)

    if current_user.is_authenticated:
        # Never linked because someone happens to be signed in: linking is
        # what the connect link on the profile is for.
        flash(
            _(
                "This %(provider)s account is not connected to any account here. "
                "To use it with yours, connect %(provider)s from your profile.",
                provider=provider.label,
            ),
            "warning",
        )
        return redirect(url_for("profile.edit_profile"))

    if not service.registration_is_open():
        flash(service.closed_registration_message(provider.label), "danger")
        return redirect(back)

    _remember_pending(provider, account, next_url)
    return redirect(url_for("identities.complete_signup"))


def sign_in(user, provider, next_url=None):
    """Sign ``user`` in after ``provider`` vouched for them.

    Only an active account, and only when Flask-Login accepts it: an
    account waiting for its confirmation, or switched off, is told so
    instead of being greeted and then found signed out on the next page.
    """
    if not user.active or not login_user(user):
        flash(_not_active(), "warning")
        return redirect(_login(next_url))
    flash(_("Signed in with %(provider)s.", provider=provider.label), "success")
    return redirect(next_url or landing_url())


def pending():
    """The new account waiting for its details, as (provider, account,
    next_url), or None when there is none or it waited too long."""
    data = session.get(PENDING)
    if not isinstance(data, dict):
        return None
    provider = oauth_provider(data.get("provider") or "")
    if provider is None or time.time() - data.get("at", 0) > PENDING_SECONDS:
        session.pop(PENDING, None)
        return None
    account = ProviderAccount(
        provider_id=data["provider_id"],
        username=data.get("username"),
        email=data.get("email"),
        details=dict(data.get("details") or {}),
    )
    return provider, account, safe_next_url(data.get("next"))


def forget_pending() -> None:
    session.pop(PENDING, None)


def open_account(provider, account, form, next_url=None):
    """Open the account the person finished on /account/complete-signup.

    An address the provider verified opens it at once and signs in. A typed
    one is answered the same whether it opened an account (which waits for
    its confirmation) or belongs to an account already, whose holder is told
    by mail: "we sent a link to that address". A product that confirms no
    addresses cannot keep that promise, and says it could not open the
    account instead.
    """
    service = IdentitiesService()
    verified = account.email is not None
    email = account.email if verified else (form.email.data or "").strip()
    try:
        user = service.open_account(provider, account, form)
    except EmailTaken:
        forget_pending()
        if not verified and email_confirmation_installed():
            service.warn_address_holder(email, provider)
            flash(_check_your_mail(email, provider), "info")
        else:
            flash(_not_opened(provider), "danger")
        return redirect(_login(next_url))
    except IdentityTaken:
        forget_pending()
        flash(
            _(
                "That sign-in was already used. Sign in with %(provider)s again.",
                provider=provider.label,
            ),
            "warning",
        )
        return redirect(_login(next_url))
    except AccountNotOpened:
        flash(
            _("Could not open your account. Please try again."),
            "danger",
        )
        return redirect(url_for("identities.complete_signup"))

    forget_pending()
    if user.active:
        return sign_in(user, provider, next_url)
    flash(_check_your_mail(email, provider), "info")
    return redirect(_login(next_url))


def _provider(name: str):
    provider = oauth_provider(name)
    if provider is None:
        raise NotFound()
    return provider


def _to_provider(provider, state: dict, back: str):
    if not is_configured(provider):
        flash(
            _(
                "Signing in with %(provider)s is not available here.",
                provider=provider.label,
            ),
            "danger",
        )
        return redirect(back)
    session[ROUND_TRIP] = {"provider": provider.name, **state}
    try:
        return oauth_client(provider.name).authorize_redirect(callback_url(provider))
    except Exception:
        current_app.logger.exception("%s: could not start the sign-in", provider.label)
        session.pop(ROUND_TRIP, None)
        flash(
            _(
                "Could not reach %(provider)s. Please try again.",
                provider=provider.label,
            ),
            "danger",
        )
        return redirect(back)


def _remember_pending(provider, account, next_url) -> None:
    session[PENDING] = {
        "provider": provider.name,
        "provider_id": account.provider_id,
        "username": account.username,
        "email": account.email,
        "details": dict(account.details),
        "next": next_url,
        "at": time.time(),
    }


def _login(next_url=None) -> str:
    return url_for("auth.login", next=next_url) if next_url else url_for("auth.login")


def _not_active() -> str:
    # The words auth's login uses for the same account.
    if email_confirmation_installed():
        return _(
            "This account is not active yet. Follow the link in the "
            "confirmation email we sent you."
        )
    return _("This account is not active. Ask an administrator to activate it.")


def _check_your_mail(email: str, provider) -> str:
    return _(
        "We sent a link to %(email)s. Follow it to confirm the address, then "
        "sign in with %(provider)s.",
        email=email,
        provider=provider.label,
    )


def _not_opened(provider) -> str:
    return _(
        "We could not open an account with these details. If you already have "
        "an account here, sign in as usual and connect %(provider)s from your "
        "profile.",
        provider=provider.label,
    )
