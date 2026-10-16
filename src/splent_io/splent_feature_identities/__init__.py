from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_identities.services import IdentitiesService

identities_bp = create_blueprint(__name__)


def init_feature(app):
    register_service(app, "IdentitiesService", IdentitiesService)


def inject_context_vars(app):
    # auth_uvlhub's login form turns "Invalid credentials" into this hint when
    # the account signs in with a provider instead of a password.
    def oauth_login_hint(email):
        return IdentitiesService().login_hint(email)

    return {"oauth_login_hint": oauth_login_hint}
