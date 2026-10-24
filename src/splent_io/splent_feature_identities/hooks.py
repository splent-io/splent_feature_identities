"""Template hooks for splent_feature_identities.

The provider features (orcid, github) put their rows in profile's
profile.edit.sections slot, and their disconnect buttons open this modal.
The modal goes in layout.scripts, once per page, so two providers share one
and it sits outside every card and form of the page.

Under a wrong password on the login page this feature can name the
providers the account signs in with (auth's auth.login.error_hint slot).
It is off unless the product sets EXTERNAL_LOGIN_PASSWORD_HINT, because it
tells whoever types an address that an account exists for it.

On auth's /account/reauthenticate it offers the providers the account signs
in with (auth.reauthenticate.methods), for an account that proves who it is
by signing in with one of them again, as one a provider opened must.
"""

from flask import current_app, render_template, request
from flask_login import current_user

from splent_framework.hooks.template_hooks import register_template_hook


def disconnect_modal():
    if request.endpoint != "profile.edit_profile":
        return ""
    return render_template("hooks/disconnect_modal.html")


def login_password_hint():
    # Only an explicit True turns it on: a product that never set it, or
    # set it to something unreadable, does not reveal its accounts.
    if current_app.config.get("EXTERNAL_LOGIN_PASSWORD_HINT") is not True:
        return ""
    from splent_io.splent_feature_identities.services import IdentitiesService

    # auth renders this slot only after a wrong email or password, never for
    # a throttled attempt or an account that is not active, so the address
    # is the one just typed into the form.
    hint = IdentitiesService().login_hint(request.form.get("email"))
    if not hint:
        return ""
    return render_template("hooks/login_password_hint.html", hint=hint)


def reauthenticate_with_providers():
    if not getattr(current_user, "is_authenticated", False):
        return ""
    from splent_io.splent_feature_auth.routes import safe_next_url
    from splent_io.splent_feature_identities.oauth import is_configured, oauth_provider
    from splent_io.splent_feature_identities.services import IdentitiesService

    linked = [
        oauth_provider(identity.provider)
        for identity in IdentitiesService().identities_of(current_user.id)
    ]
    providers = [p for p in linked if p is not None and is_configured(p)]
    if not providers:
        return ""
    return render_template(
        "hooks/reauthenticate_providers.html",
        providers=sorted(providers, key=lambda p: p.label),
        next_url=safe_next_url(request.values.get("next")),
    )


register_template_hook("layout.scripts", disconnect_modal)
register_template_hook("auth.login.error_hint", login_password_hint)
register_template_hook("auth.reauthenticate.methods", reauthenticate_with_providers)
