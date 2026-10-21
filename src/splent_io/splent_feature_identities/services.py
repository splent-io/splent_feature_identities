from flask import current_app
from flask_babel import gettext as _
from splent_framework.services.BaseService import BaseService

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_identities.repositories import (
    ExternalIdentityRepository,
)
from splent_io.splent_feature_identities.signals import identity_disconnected

# The blueprint of splent_feature_signup, the optional feature that opens
# registration. A product without it is closed: its accounts are opened by
# an administrator. signup registers no service, and the app keeps no list of
# its features, so its blueprint is how a product tells that it has signup.
SIGNUP_BLUEPRINT = "signup"


class IdentitiesService(BaseService):
    """Who signs in with which provider account.

    The rules every provider follows: an identity resolves to the account it
    is linked to, and a sign-in never joins an existing account because an
    email matches (nothing proves the person owns that address). Linking
    happens from inside the account, through the connect flow.
    """

    def __init__(self):
        super().__init__(ExternalIdentityRepository())

    def identities_of(self, user_id: int):
        return self.repository.get_all_by_user(user_id)

    def get_identity(self, provider: str, provider_id):
        return self.repository.get_by_provider_id(provider, provider_id)

    def linked_user(self, provider: str, provider_id) -> User | None:
        identity = self.repository.get_by_provider_id(provider, provider_id)
        if identity and identity.user_id:
            return self.repository.session.get(User, identity.user_id)
        return None

    def email_in_use(self, email: str | None) -> bool:
        """Whether an account, or another provider identity, claims the email."""
        if not email:
            return False
        if User.query.filter_by(email=email).first() is not None:
            return True
        return self.repository.get_by_email(email) is not None

    def add_identity(
        self,
        user_id: int,
        provider: str,
        provider_id,
        provider_username: str | None = None,
        email: str | None = None,
        commit: bool = True,
    ):
        return self.repository.create(
            commit=commit,
            user_id=user_id,
            provider=provider,
            provider_id=str(provider_id),
            provider_username=provider_username,
            email=email,
        )

    def disconnect(self, user, provider: str, provider_id) -> bool:
        """Unlink one of the user's own identities. False if it is not theirs."""
        identity = self.repository.get_by_provider_id(provider, provider_id)
        if not identity or identity.user_id != user.id:
            return False
        self.repository.delete(identity.id)
        identity_disconnected.send(
            current_app._get_current_object(),
            user=user,
            provider=provider,
            provider_id=str(provider_id),
        )
        return True

    def registration_is_open(self) -> bool:
        """Whether signing in through a provider may open a new account.

        Only when the product installs signup. Products are closed by
        default, and a provider must not be a way around that. Signing in
        to an account already linked, and linking a provider from inside an
        account, work either way.
        """
        return SIGNUP_BLUEPRINT in current_app.blueprints

    def closed_registration_message(self, provider: str) -> str:
        """What a provider tells a visitor whose sign-in would have opened
        an account in a closed product. ``provider`` is the name shown to
        people (ORCID, GitHub).

        It names no account and no address, so it tells a stranger nothing
        about who has an account here.
        """
        return _(
            "New accounts are opened by an administrator, so signing in with "
            "%(provider)s cannot create one. Ask an administrator for access. "
            "If you already have an account, sign in as usual and connect "
            "%(provider)s from your profile.",
            provider=provider,
        )

    def sign_in_providers(self, email: str | None) -> list[str]:
        """The providers the account with this email signs in with, by name.

        Empty for an unknown address and for an account without a linked
        provider.
        """
        if not email:
            return []
        user = User.query.filter_by(email=email.strip()).first()
        if not user:
            return []
        return sorted(
            {i.provider.upper() for i in self.repository.get_all_by_user(user.id)}
        )

    def login_hint(self, email: str | None) -> str | None:
        """When email+password login fails, name the provider the account uses.

        An account created through a provider has no password its owner
        knows, so a wrong one is the expected outcome there. None when the
        account has no linked provider, or there is no such account.
        """
        providers = self.sign_in_providers(email)
        if not providers:
            return None
        return _(
            "This account signs in with %(providers)s. Continue with it below.",
            providers=f" {_('or')} ".join(providers),
        )
