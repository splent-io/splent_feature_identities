from flask import current_app
from splent_framework.services.BaseService import BaseService

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_identities.repositories import (
    ExternalIdentityRepository,
)
from splent_io.splent_feature_identities.signals import identity_disconnected


class IdentitiesService(BaseService):
    """Who signs in with which provider account.

    The rules every provider follows, as in uvlhub: an identity resolves to
    the account it is linked to, and a sign-in never joins an existing account
    because an email matches (nothing proves the person owns that address).
    Linking happens from inside the account, through the connect flow.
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

    def login_hint(self, email: str | None) -> str | None:
        """When email+password login fails, name the provider the account uses.

        An account created through ORCID or GitHub has no usable password
        until its owner resets it.
        """
        if not email:
            return None
        user = User.query.filter_by(email=email.strip()).first()
        if not user:
            return None
        providers = sorted(
            {i.provider.upper() for i in self.repository.get_all_by_user(user.id)}
        )
        if not providers:
            return None
        return (
            f"This account signs in with {' or '.join(providers)}. "
            "Use that option above, or reset your password to set one."
        )
