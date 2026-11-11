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

A connect is for an account that may act sensitively (auth's
User.may_act_sensitively: one carried over unconfirmed confirms its address
first) and that signed in a moment ago (auth's reauth): linking gives the
account a new way in, so a session left open somewhere is not enough.
begin_reauth, which auth's /account/reauthenticate offers through
routes.reauthenticate_with, proves who is signed in by signing in with a
provider the account is linked to.

finish() reads who signed in from the provider and then

- signs in to the account the provider account is linked to, when it is
  active;
- links it to the account that started a connect;
- proves who is signed in, for a re-authentication, when it is the
  provider account linked to the account that started it;
- or, when it is linked to nobody and the product opens accounts, sends the
  person to /account/complete-signup (routes.py), where the account is
  opened once they have checked the details the provider gave.

An address the provider verified opens the account there and then. One the
person typed opens nothing yet when the product confirms addresses: a link
goes to it (SIGNUP_LINK_SECONDS), and the account is opened when the person
follows it and signs in with the same provider account once more. So no
account ever holds an address nobody confirmed together with a provider
account somebody else controls, and a second sign-in answers the same
whether the address had an account or not.

What the round trip needs between the two requests lives in the session
under ROUND_TRIP, a new account waiting for its details under PENDING for
PENDING_SECONDS, and an address confirmed through the link under CONFIRMED,
for as long, until the provider says who is back.

The callback's address carries the provider's code, so every answer of
finish() goes through auth's keep_token_private: the page it redirects to
gets no Referer from it.
"""

import dataclasses
import time

from flask import (
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_babel import gettext as _
from flask_login import current_user, login_user
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import NotFound
from splent_framework.urls import safe_next_url

from splent_io.splent_feature_auth.decorators import (
    confirm_email_first,
    reauthenticate_first,
)
from splent_io.splent_feature_auth.forms import ConfirmForm
from splent_io.splent_feature_auth.reauth import (
    mark_authenticated,
    recently_authenticated,
)
from splent_io.splent_feature_auth.routes import landing_url
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_auth.tokens import keep_token_private
from splent_io.splent_feature_identities.forms import complete_signup_form_class
from splent_io.splent_feature_identities.oauth import (
    ProviderAccount,
    ProviderError,
    callback_url,
    is_configured,
    oauth_client,
    oauth_provider,
    public_url,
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
#: An address confirmed through the link, waiting for the provider to say
#: the same person is back.
CONFIRMED = "identities_confirmed"
#: How long the link mailed to a typed address works.
SIGNUP_LINK_SECONDS = 24 * 60 * 60
#: What the link is signed for, so no other value the app signs passes for one.
SIGNUP_LINK_SALT = "identities-complete-signup"
# What the link does not carry of the form the person sent: its plumbing,
# and the address, which it carries apart.
_NOT_CARRIED = frozenset({"csrf_token", "submit", "email"})


def begin_sign_in(name: str, next_url: str | None = None):
    """Send the visitor to the provider to sign in, and afterwards to
    ``next_url`` (by default, the request's ``next``)."""
    provider = _provider(name)
    if next_url is None:
        next_url = request.args.get("next")
    next_url = safe_next_url(next_url)
    return _to_provider(
        provider, {"mode": "sign_in", "next": next_url}, _login(next_url)
    )


def begin_connect(name: str):
    """Send the signed-in user to the provider to link an account of it.

    An account that may not act sensitively yet is sent to confirm its
    address first, and a sign-in that is not recent to prove who it is
    again, which comes back here and carries on to the provider.
    """
    provider = _provider(name)
    profile = url_for("profile.edit_profile")
    if not current_user.may_act_sensitively():
        return confirm_email_first(next_url=profile)
    if not recently_authenticated():
        return reauthenticate_first()
    return _to_provider(
        provider,
        {"mode": "connect", "user_id": current_user.id},
        profile,
    )


def begin_reauth(name: str, next_url: str | None = None):
    """Send the signed-in user to the provider to prove who they are again,
    and afterwards to ``next_url``. Back at the callback, only the provider
    account linked to this account proves it."""
    provider = _provider(name)
    next_url = safe_next_url(next_url)
    back = _reauthenticate(next_url)
    if IdentitiesService().identity_of(current_user.id, provider.name) is None:
        flash(
            _(
                "Your account is not connected to %(provider)s.",
                provider=provider.label,
            ),
            "danger",
        )
        return redirect(back)
    return _to_provider(
        provider,
        {"mode": "reauth", "user_id": current_user.id, "next": next_url},
        back,
    )


def finish(name: str):
    """The provider's callback: sign in, link, prove who is signed in, or
    start a new account. Whatever it answers sends no Referer, since its
    address carries the provider's code."""
    return keep_token_private(_finish(name))


def _finish(name: str):
    provider = _provider(name)
    state = session.pop(ROUND_TRIP, None) or {}
    if state.get("provider") != provider.name:
        state = {}
    connect = state.get("mode") == "connect"
    reauth = state.get("mode") == "reauth"
    next_url = safe_next_url(state.get("next"))
    if connect:
        back = url_for("profile.edit_profile")
    elif reauth:
        back = _reauthenticate(next_url)
    else:
        back = _login(next_url)

    if (connect or reauth) and (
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
    if reauth:
        identity = service.get_identity(provider.name, account.provider_id)
        if identity is None or identity.user_id != current_user.id:
            flash(
                _(
                    "That %(provider)s account is not the one connected to "
                    "yours. Sign in with that one.",
                    provider=provider.label,
                ),
                "danger",
            )
            return redirect(back)
        mark_authenticated()
        return redirect(next_url or url_for("auth.my_account"))

    if connect:
        if not current_user.may_act_sensitively():
            return confirm_email_first(next_url=url_for("profile.edit_profile"))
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

    # Set by the link mailed to a typed address, for this sign-in only.
    confirmed = session.pop(CONFIRMED, None)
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

    if _confirms(confirmed, provider, account):
        if confirmed.get("link_existing"):
            return _link_confirmed(provider, account, confirmed, next_url)
        return _open_confirmed(provider, account, confirmed, next_url)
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
    """What the person finished on /account/complete-signup leads to.

    An address the provider verified opens the account at once and signs
    in. A typed one, when the product confirms addresses, opens nothing:
    the answer is "we sent a link to that address" whether the address has
    an account or not. The link opens an account for a free address and
    connects the provider to the account of a taken one, once followed and
    signed in with the same provider account. A product that confirms no
    addresses opens the account with the typed address at once, and says it
    could not when
    the address is taken, as its sign-up form would.
    """
    if account.email is None and email_confirmation_installed():
        return _mail_signup_link(provider, account, form, next_url)
    try:
        user = IdentitiesService().open_account(provider, account, form)
    except EmailTaken:
        forget_pending()
        flash(_not_opened(provider), "danger")
        return redirect(_login(next_url))
    except IdentityTaken:
        forget_pending()
        flash(_already_used(provider), "warning")
        return redirect(_login(next_url))
    except AccountNotOpened:
        flash(_could_not_open(), "danger")
        return redirect(url_for("identities.complete_signup"))

    forget_pending()
    return sign_in(user, provider, next_url)


def show_signup_link(token: str):
    """The page the link mailed to a typed address opens: a button, and
    nothing else, so a mail scanner that opens every link confirms nothing
    and starts no sign-in. The button posts to follow_signup_link."""
    data = _read_signup_link(token)
    provider = oauth_provider(data["provider"]) if data else None
    if provider is None:
        return _stale_signup_link()
    if current_user.is_authenticated:
        return redirect(landing_url())
    return render_template(
        "identities/confirm_signup.html",
        form=ConfirmForm(),
        provider=provider,
        email=data["email"],
        link_existing=bool(data.get("link_existing")),
    )


def follow_signup_link(token: str):
    """The button of the link mailed to a typed address: the address is the
    person's.

    The account is not opened yet. Whoever follows the link goes to the
    provider to sign in once more, and only when it is the provider account
    that asked for the link does finish() open the account. Someone who has
    the link without that provider account (the holder of an address
    someone else typed) opens nothing.
    """
    data = _read_signup_link(token)
    provider = oauth_provider(data["provider"]) if data else None
    if provider is None:
        return _stale_signup_link()
    if current_user.is_authenticated:
        return redirect(landing_url())
    session[CONFIRMED] = {**data, "at": time.time()}
    return begin_sign_in(provider.name, data.get("next"))


def _stale_signup_link():
    flash(
        _("That link has expired or is not valid. Sign in again to start over."),
        "warning",
    )
    return redirect(url_for("auth.login"))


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


def _mail_signup_link(provider, account, form, next_url):
    email = (form.email.data or "").strip()
    forget_pending()
    service = IdentitiesService()
    if service.get_identity(provider.name, account.provider_id) is not None:
        flash(_already_used(provider), "warning")
        return redirect(_login(next_url))
    hours = SIGNUP_LINK_SECONDS // 3600
    existing = service.account_to_link(email, provider)
    link = public_url(
        "identities.confirm_signup",
        token=_signup_link_token(
            provider,
            account,
            existing.email if existing is not None else email,
            next_url,
            link_existing=existing is not None,
        ),
    )
    if existing is not None:
        service.mail_link_to_account(existing, provider, account, link, hours=hours)
    else:
        service.mail_signup_link(email, provider, account, link, hours=hours)
    flash(_check_your_mail(email, provider), "info")
    return redirect(_login(next_url))


def _signup_link_token(provider, account, email, next_url, link_existing=False) -> str:
    """The signed token of the link: who signed in, the address, the form
    the person sent, as sent, so following the link opens the account with
    what they checked, and whether it connects the account the address
    already had (decided when it is mailed, so an address taken later opens
    nothing)."""
    fields = [
        [name, value]
        for name, value in request.form.items(multi=True)
        if name not in _NOT_CARRIED
    ]
    return _serializer().dumps(
        {
            "provider": provider.name,
            "provider_id": account.provider_id,
            "email": email,
            "form": fields,
            "next": next_url,
            "link_existing": link_existing,
        }
    )


def _read_signup_link(token: str) -> dict | None:
    try:
        data = _serializer().loads(token, max_age=SIGNUP_LINK_SECONDS)
    except BadData:
        # Expired, tampered with, or not a link of ours.
        return None
    if not isinstance(data, dict) or not all(
        isinstance(data.get(key), str) for key in ("provider", "provider_id", "email")
    ):
        return None
    return data


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"], salt=SIGNUP_LINK_SALT
    )


def _confirms(confirmed, provider, account) -> bool:
    """Whether the address confirmed through the link belongs to this
    sign-in: the same provider account, back in time."""
    return (
        isinstance(confirmed, dict)
        and confirmed.get("provider") == provider.name
        and confirmed.get("provider_id") == account.provider_id
        and time.time() - confirmed.get("at", 0) <= PENDING_SECONDS
    )


def _link_confirmed(provider, account, confirmed, next_url):
    """Connect the provider account to the account whose address the person
    proved through the link, now that the provider says the same person is
    back, and sign in."""
    service = IdentitiesService()
    user = service.account_to_link(confirmed["email"], provider)
    if user is None:
        flash(_not_opened(provider), "danger")
        return redirect(_login(next_url))
    error = service.link(user, provider, account, address_confirmed=True)
    if error:
        flash(error, "danger")
        return redirect(_login(next_url))
    return sign_in(user, provider, next_url)


def _open_confirmed(provider, account, confirmed, next_url):
    """Open the account whose address the person confirmed, now that the
    provider says the same person is back, and sign in."""
    form = complete_signup_form_class()(
        formdata=MultiDict([*confirmed.get("form", []), ("email", confirmed["email"])]),
        meta={"csrf": False},
    )
    if not form.validate():
        # What they sent then no longer passes (a field became required
        # since): they start over.
        flash(_could_not_open(), "danger")
        return redirect(_login(next_url))
    try:
        # The address is the one the link went to, whatever the provider
        # says now.
        user = IdentitiesService().open_account(
            provider, dataclasses.replace(account, email=None), form, confirmed=True
        )
    except EmailTaken:
        flash(_not_opened(provider), "danger")
        return redirect(_login(next_url))
    except IdentityTaken:
        flash(_already_used(provider), "warning")
        return redirect(_login(next_url))
    except AccountNotOpened:
        flash(_could_not_open(), "danger")
        return redirect(_login(next_url))
    return sign_in(user, provider, next_url)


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


def _reauthenticate(next_url=None) -> str:
    if next_url:
        return url_for("auth.reauthenticate", next=next_url)
    return url_for("auth.reauthenticate")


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


def _already_used(provider) -> str:
    return _(
        "That sign-in was already used. Sign in with %(provider)s again.",
        provider=provider.label,
    )


def _could_not_open() -> str:
    return _("Could not open your account. Please try again.")


def _not_opened(provider) -> str:
    return _(
        "We could not open an account with these details. If you already have "
        "an account here, sign in as usual and connect %(provider)s from your "
        "profile.",
        provider=provider.label,
    )
