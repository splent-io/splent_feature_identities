from flask import abort, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from flask_login import current_user
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import (
    confirm_email_first,
    login_required,
)
from splent_io.splent_feature_auth.forms import ConfirmForm
from splent_io.splent_feature_auth.routes import landing_url
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_auth.tokens import keep_token_private
from splent_io.splent_feature_identities import flow, identities_bp
from splent_io.splent_feature_identities.forms import complete_signup_form
from splent_io.splent_feature_identities.oauth import oauth_provider
from splent_io.splent_feature_identities.services import LastWayIn

identities_service = service_proxy("IdentitiesService")


@identities_bp.after_request
def _keep_the_link_to_this_page(response):
    """The page the link mailed to a typed address opens carries its token
    in the address: it sends it nowhere else (auth's keep_token_private)."""
    if request.endpoint == "identities.confirm_signup":
        keep_token_private(response)
    return response


@identities_bp.route("/account/identities", methods=["GET"])
@login_required
def view_identities():
    identities = identities_service.identities_of(current_user.id)
    return render_template(
        "identities/identities.html",
        identities=identities,
        user=current_user,
        providers={i.provider: oauth_provider(i.provider) for i in identities},
        # The last way the account signs in offers "Set a password" instead.
        can_disconnect={
            i.provider: identities_service.keeps_a_way_in(
                current_user, i.provider, i.provider_id
            )
            for i in identities
        },
    )


def _set_a_password_first(provider: str):
    """The account signs in only with this provider: it sets a password of
    its own first, on auth's My account."""
    registered = oauth_provider(provider)
    flash(
        _(
            "%(provider)s is the only way your account signs in. Set a password "
            "first, then disconnect it.",
            provider=registered.label if registered else provider,
        ),
        "warning",
    )
    return redirect(url_for("auth.my_account", _anchor="password"))


@identities_bp.route("/account/disconnect/<provider>/<provider_id>", methods=["POST"])
@login_required
def disconnect_identity(provider, provider_id):
    if not current_user.may_act_sensitively():
        return confirm_email_first(next_url=url_for("profile.edit_profile"))
    try:
        disconnected = identities_service.disconnect(
            current_user, provider, provider_id
        )
    except LastWayIn:
        return _set_a_password_first(provider)
    if not disconnected:
        flash(_("Identity not found or unauthorized."), "danger")
        return redirect(url_for("profile.edit_profile"))

    registered = oauth_provider(provider)
    flash(
        _(
            "Disconnected %(provider)s.",
            provider=registered.label if registered else provider,
        ),
        "success",
    )
    return redirect(url_for("profile.edit_profile"))


@identities_bp.route("/account/complete-signup", methods=["GET", "POST"])
def complete_signup():
    """The last step of opening an account through a provider.

    The person checks what the provider said about them (name, surname),
    adds what it did not say, and gives an address when the provider
    verified none. The account only exists once this is sent.
    """
    waiting = flow.pending()
    if waiting is None:
        flash(_("That sign-in has expired. Please sign in again."), "warning")
        return redirect(url_for("auth.login"))
    provider, account, next_url = waiting

    # Signed in meanwhile, in another tab: there is no account to open.
    if current_user.is_authenticated:
        flow.forget_pending()
        return redirect(next_url or landing_url())
    if not identities_service.registration_is_open():
        flow.forget_pending()
        flash(identities_service.closed_registration_message(provider.label), "danger")
        return redirect(url_for("auth.login"))

    form = complete_signup_form(account)
    if form.validate_on_submit():
        return flow.open_account(provider, account, form, next_url)
    return render_template(
        "identities/complete_signup.html",
        form=form,
        provider=provider,
        account=account,
        confirms=email_confirmation_installed(),
    )


@identities_bp.route("/account/complete-signup/<token>", methods=["GET", "POST"])
def confirm_signup(token):
    """The link mailed to an address typed on the last step.

    The GET shows a button and nothing else, so a mail scanner that opens
    every link confirms nothing. The POST confirms the address, and the
    account is opened once the person signs in with the same provider
    account again, where the button leads (flow.follow_signup_link). A
    product that closed meanwhile says so there, as for any sign-in that
    would open an account.
    """
    if request.method == "POST":
        if not ConfirmForm().validate_on_submit():
            abort(400)
        return flow.follow_signup_link(token)
    return flow.show_signup_link(token)


@identities_bp.route("/account/reauthenticate/<provider>", methods=["POST"])
@login_required
def reauthenticate_with(provider):
    """Prove who you are by signing in again with a provider the account is
    connected to, from auth's /account/reauthenticate."""
    if not ConfirmForm().validate_on_submit():
        abort(400)
    return flow.begin_reauth(provider, request.form.get("next"))
