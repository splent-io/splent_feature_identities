from flask import flash, redirect, render_template, url_for
from flask_login import current_user
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import login_required
from splent_io.splent_feature_identities import identities_bp

identities_service = service_proxy("IdentitiesService")


@identities_bp.route("/account/identities", methods=["GET"])
@login_required
def view_identities():
    identities = identities_service.identities_of(current_user.id)
    return render_template(
        "identities/identities.html", identities=identities, user=current_user
    )


@identities_bp.route("/account/disconnect/<provider>/<provider_id>", methods=["POST"])
@login_required
def disconnect_identity(provider, provider_id):
    if not identities_service.disconnect(current_user, provider, provider_id):
        flash("Identity not found or unauthorized.", "danger")
        return redirect(url_for("profile.edit_profile"))

    flash(f"Disconnected {provider}.", "success")
    return redirect(url_for("profile.edit_profile"))
