from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_identities.services import IdentitiesService

identities_bp = create_blueprint(__name__)


def init_feature(app):
    from splent_io.splent_feature_identities.config import inject_config

    inject_config(app)
    register_service(app, "IdentitiesService", IdentitiesService)


def inject_context_vars(app):
    return {}
