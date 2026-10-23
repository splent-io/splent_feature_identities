from flask import flash, redirect, render_template, url_for
from flask_babel import gettext as _
from flask_login import current_user
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import login_required
from splent_io.splent_feature_auth.routes import landing_url
from splent_io.splent_feature_auth.services import email_confirmation_installed
from splent_io.splent_feature_identities import flow, identities_bp
from splent_io.splent_feature_identities.forms import complete_signup_form
from splent_io.splent_feature_identities.oauth import oauth_provider

identities_service = service_proxy("IdentitiesService")


@identities_bp.route("/account/identities", methods=["GET"])
@login_required
def view_identities():
    identities = identities_service.identities_of(current_user.id)
    return render_template(
        "identities/identities.html",
        identities=identities,
        user=current_user,
        providers={i.provider: oauth_provider(i.provider) for i in identities},
    )


@identities_bp.route("/account/disconnect/<provider>/<provider_id>", methods=["POST"])
@login_required
def disconnect_identity(provider, provider_id):
    if not identities_service.disconnect(current_user, provider, provider_id):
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


@identities_bp.route("/account/complete-signup/<token>", methods=["GET"])
def confirm_signup(token):
    """The link mailed to an address typed on the last step.

    Following it confirms the address. The account is opened once the
    person signs in with the same provider account again, where the link
    leads (flow.follow_signup_link). A product that closed meanwhile says
    so there, as for any sign-in that would open an account.
    """
    return flow.follow_signup_link(token)
