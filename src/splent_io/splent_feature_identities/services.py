import secrets

from flask import current_app
from flask_babel import gettext as _
from splent_framework.services.BaseService import BaseService
from splent_framework.services.service_locator import get_all_services, service_proxy
from sqlalchemy.exc import IntegrityError

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_identities.oauth import oauth_provider
from splent_io.splent_feature_identities.repositories import (
    ExternalIdentityRepository,
)
from splent_io.splent_feature_identities.signals import (
    identity_disconnected,
    identity_linked,
)
from splent_io.splent_feature_profile.services import (
    UserProfileService,
    profile_values,
)

# The blueprint of splent_feature_signup, the optional feature that opens
# registration. A product without it is closed: its accounts are opened by
# an administrator. signup registers no service, and the app keeps no list of
# its features, so its blueprint is how a product tells that it has signup.
SIGNUP_BLUEPRINT = "signup"

# Through the locator, so a feature that refines AuthenticationService is the
# one that opens the account.
authentication_service = service_proxy("AuthenticationService")

# What the form a new account is opened with carries that is not for the
# listeners of user-registered: the address, which goes to create_user by
# name, the names create_user and the signal keep for themselves, and the
# form's plumbing.
_NOT_PASSED_ON = frozenset(
    {
        "email",
        "password",
        "role",
        "active",
        "user",
        "sender",
        "provider",
        "email_verified",
        "submit",
        "csrf_token",
        "next",
    }
)


class AccountNotOpened(Exception):
    """A provider sign-in could not open an account, and none was left
    behind."""


class EmailTaken(AccountNotOpened):
    """Another account already has the address."""


class IdentityTaken(AccountNotOpened):
    """The provider account got linked to an account meanwhile (the same
    sign-in finished twice, from two tabs)."""


class LastWayIn(Exception):
    """Disconnecting the provider account would leave the account with no
    way to sign in: it has no password of its own and no other provider.
    It sets a password first (auth's My account)."""


#: What email_verified_via says of an address typed on the last step and
#: confirmed through the link this feature mails (flow.follow_signup_link).
VERIFIED_BY_SIGNUP_LINK = "signup_link"


class IdentitiesService(BaseService):
    """Who signs in with which provider account.

    The rules every provider follows: an identity resolves to the account it
    is linked to, and a sign-in never joins an existing account because an
    email matches (nothing proves the person owns that address). Linking
    happens from inside the account, through the connect flow, or from the
    link mailed to the account's address, followed and then signed in with
    the same provider account, and an account links one account of each
    provider at most. Linking and
    unlinking are for an account that may act sensitively (auth's
    User.may_act_sensitively: one carried over unconfirmed confirms its
    address first), both are mailed to the owner, and the last way an
    account signs in is never unlinked.
    """

    def __init__(self):
        super().__init__(ExternalIdentityRepository())

    def identities_of(self, user_id: int):
        return self.repository.get_all_by_user(user_id)

    def get_identity(self, provider: str, provider_id):
        return self.repository.get_by_provider_id(provider, provider_id)

    def identity_of(self, user_id: int, provider: str):
        """The account's identity on ``provider``, or None."""
        return self.repository.get_by_user_and_provider(user_id, provider)

    def linked_user(self, provider: str, provider_id) -> User | None:
        identity = self.repository.get_by_provider_id(provider, provider_id)
        if identity and identity.user_id:
            return self.repository.session.get(User, identity.user_id)
        return None

    def add_identity(
        self,
        user_id: int,
        provider: str,
        provider_id,
        provider_username: str | None = None,
        provider_email_verified: str | None = None,
        commit: bool = True,
    ):
        return self.repository.create(
            commit=commit,
            user_id=user_id,
            provider=provider,
            provider_id=str(provider_id),
            provider_username=provider_username,
            provider_email_verified=provider_email_verified,
        )

    def refresh_username(self, identity, username: str | None) -> None:
        """Keep the name the provider account goes by (a GitHub login that
        was renamed) up to date when its owner signs in."""
        if username and identity.provider_username != username:
            identity.provider_username = username
            self.repository.session.commit()

    def link(self, user, provider, account, address_confirmed=False) -> str | None:
        """Link the provider account to ``user``, who is signed in, or who
        has just proved the account's address (``address_confirmed``: the
        link mailed to it, see account_to_link).

        ``provider`` is the OAuthProvider and ``account`` the ProviderAccount
        its callback read. Returns None when it is linked (or already was),
        and otherwise the message that says why it was not. A new link is
        announced (identity-linked) and mailed to the owner.
        """
        if not address_confirmed and not user.may_act_sensitively():
            return _(
                "Confirm your email address before connecting %(provider)s.",
                provider=provider.label,
            )
        existing = self.get_identity(provider.name, account.provider_id)
        if existing is not None:
            if existing.user_id == user.id:
                return None
            return _(
                "This %(provider)s account is already connected to another "
                "account here.",
                provider=provider.label,
            )
        if self.identity_of(user.id, provider.name) is not None:
            return _(
                "Your account is already connected to another %(provider)s "
                "account. Disconnect that one first.",
                provider=provider.label,
            )
        try:
            self.add_identity(
                user.id,
                provider.name,
                account.provider_id,
                provider_username=account.username,
                provider_email_verified=_proof(account.email, user.email),
            )
        except IntegrityError:
            # The same connect finished twice, or another account took the
            # provider account in between.
            self.repository.session.rollback()
            current_app.logger.warning(
                "Could not link %s %s to user %s",
                provider.name,
                account.provider_id,
                user.id,
            )
            return _(
                "Could not connect %(provider)s. Please try again.",
                provider=provider.label,
            )
        identity_linked.send(
            current_app._get_current_object(),
            user=user,
            provider=provider.name,
            provider_id=str(account.provider_id),
        )
        self.mail_owner(
            user,
            provider,
            _(
                "%(provider)s was connected to your account",
                provider=provider.label,
            ),
            _(
                "The %(provider)s account %(account)s was connected to your "
                "account here, and signs in to it from now on.\n\n"
                "If it was you, there is nothing to do. If it was not, sign "
                "in, disconnect it from your profile, change your password "
                "and contact the site's team.",
                provider=provider.label,
                account=account.username or account.provider_id,
            ),
        )
        return None

    def open_account(self, provider, account, form, confirmed=False) -> User:
        """Open an account for someone ``provider`` vouches for, linked to it.

        ``form`` is the one the person finished opening it with (forms.py):
        the address when the provider verified none, and the profile's
        fields. The account is opened through auth's create_user, so every
        listener of user-registered hears about it, the way a sign-up is
        heard: the profile, a confirmation feature, a search index. The
        signal also carries ``provider`` and ``email_verified``.

        An address the provider verified opens the account at once, and so
        does a typed one the person ``confirmed`` through the link the flow
        mails (flow.follow_signup_link). Any other typed address is not
        verified, and auth decides whether the account waits for it: the
        flow only gets here with one in a product that confirms no
        addresses.

        Raises EmailTaken when another account has the address, IdentityTaken
        when the provider account was linked meanwhile, and AccountNotOpened
        when the account could not be opened. Nothing is left behind.
        """
        by_provider = account.email is not None
        verified = by_provider or confirmed
        email = account.email if by_provider else (form.email.data or "").strip()
        if not email or not authentication_service.is_email_available(email):
            raise EmailTaken()
        if self.get_identity(provider.name, account.provider_id) is not None:
            raise IdentityTaken()

        passed_on = {
            name: value
            for name, value in form.data.items()
            if name not in _NOT_PASSED_ON
        }
        create = {"active": True} if verified else {}
        if verified:
            create["email_verified_via"] = (
                provider.name if by_provider else VERIFIED_BY_SIGNUP_LINK
            )
        try:
            user = authentication_service.create_user(
                email=email,
                # Nobody knows it, so auth keeps it unusable: the owner signs
                # in through the provider, and sets a password of their own
                # (My account, a reset link) if they want one. Until then the
                # provider cannot be disconnected (LastWayIn).
                password=secrets.token_urlsafe(32),
                usable_password=False,
                account_origin=provider.name,
                role="user",
                **create,
                **passed_on,
                provider=provider.name,
                email_verified=verified,
            )
        except IntegrityError as exc:
            # Another account took the address between the check and the
            # insert.
            self.repository.session.rollback()
            raise EmailTaken() from exc
        except Exception as exc:
            self.repository.session.rollback()
            current_app.logger.exception(
                "Could not open an account through %s", provider.name
            )
            raise AccountNotOpened() from exc

        _save_profile(user, form)
        try:
            self.add_identity(
                user.id,
                provider.name,
                account.provider_id,
                provider_username=account.username,
                # The provider's proof only: an address confirmed through
                # the link was verified here, not by the provider.
                provider_email_verified=email if by_provider else None,
            )
        except IntegrityError as exc:
            self.repository.session.rollback()
            _discard(user)
            raise IdentityTaken() from exc
        return user

    def account_to_link(self, email: str, provider) -> User | None:
        """The account a provider sign-in may be linked to by proving
        ``email``, or None.

        Not one that is switched off or must reset its password (a probable
        takeover), and not one already linked to an account of ``provider``.
        """
        user = authentication_service.find_by_email(email)
        if user is None or user.is_disabled or user.must_reset_password:
            return None
        if self.identity_of(user.id, provider.name) is not None:
            return None
        return user

    def mail_link_to_account(self, user, provider, account, link: str, hours: int):
        """Mail the holder of an account the link that connects the provider
        account that asked for it. The mail names that provider account, so
        whoever did not ask knows it was not them, and nothing changes
        without the link and a new sign-in as that provider account.
        Returns whether a mail went.
        """
        subject = _("Connect %(provider)s to your account", provider=provider.label)
        body = _(
            "Someone signed in with %(provider)s as %(account)s and gave this "
            "address, which already has an account here.\n\n"
            "If it was you, follow this link. You sign in with %(provider)s "
            "once more and it is connected to your account:\n\n"
            "%(link)s\n\n"
            "The link works for %(hours)s hours. If it was not you, ignore "
            "this message: nothing changes without it.",
            provider=provider.label,
            account=account.username or account.provider_id,
            link=link,
            hours=hours,
        )
        return _mail(user.email, subject, body, provider)

    def mail_signup_link(self, email: str, provider, account, link: str, hours: int):
        """Mail the link that opens an account with a typed address.

        Only to an address without an account. The holder of one that has
        an account is told someone tried instead (warn_address_holder), and
        the person who typed it reads the same answer either way. The mail
        names the provider account that asked, so whoever did not ask knows
        it was not them. Returns whether a mail went.
        """
        if not authentication_service.is_email_available(email):
            return self.warn_address_holder(email, provider)
        subject = _("Confirm your address to open your account")
        body = _(
            "Someone signed in with %(provider)s as %(account)s and asked to "
            "open an account here with this address.\n\n"
            "If it was you, follow this link to confirm the address. You sign "
            "in with %(provider)s once more and your account is open:\n\n"
            "%(link)s\n\n"
            "The link works for %(hours)s hours. If it was not you, ignore "
            "this message: no account is opened without it.",
            provider=provider.label,
            account=account.username or account.provider_id,
            link=link,
            hours=hours,
        )
        return _mail(email, subject, body, provider)

    def warn_address_holder(self, email: str, provider) -> bool:
        """Tell the holder of ``email`` that someone tried to open an account
        with it through ``provider``.

        A sign-in that typed an address with an account here is answered
        exactly like one that opened an account ("we sent you a link"), so
        whoever typed it learns nothing about the address. The holder hears
        about it instead, and how to connect the provider if it was them.
        Sent through the product's MailService. Returns whether it went.
        """
        subject = _("Someone tried to open an account with your address")
        body = _(
            "Someone tried to open an account with this address by signing in "
            "with %(provider)s. This address already has an account, so no "
            "other one was opened.\n\n"
            "If it was you, sign in as usual and connect %(provider)s from "
            "your profile. If it was not, you do not need to do anything.",
            provider=provider.label,
        )
        return _mail(email, subject, body, provider)

    def keeps_a_way_in(self, user, provider: str, provider_id=None) -> bool:
        """Whether ``user`` still signs in once its ``provider`` identity
        (the one with ``provider_id``, when given) is disconnected: with a
        password of its own, or with another provider account."""
        if user.has_usable_password:
            return True
        return any(
            identity.provider != provider
            or (provider_id is not None and identity.provider_id != str(provider_id))
            for identity in self.repository.get_all_by_user(user.id)
        )

    def disconnect(self, user, provider: str, provider_id) -> bool:
        """Unlink one of the user's own identities. False if it is not
        theirs, or if the account may not act sensitively yet (one carried
        over whose address nobody confirmed). Raises LastWayIn, and unlinks
        nothing, when it is the account's last way to sign in.

        The unlink is announced (identity-disconnected) and mailed to the
        owner.
        """
        identity = self.repository.get_by_provider_id(provider, provider_id)
        if not identity or identity.user_id != user.id:
            return False
        if not user.may_act_sensitively():
            return False
        if not self.keeps_a_way_in(user, provider, provider_id):
            raise LastWayIn()
        self.repository.delete(identity.id)
        identity_disconnected.send(
            current_app._get_current_object(),
            user=user,
            provider=provider,
            provider_id=str(provider_id),
        )
        label = _label(provider)
        self.mail_owner(
            user,
            oauth_provider(provider),
            _("%(provider)s was disconnected from your account", provider=label),
            _(
                "The %(provider)s account %(account)s no longer signs in to "
                "your account here.\n\n"
                "If it was you, there is nothing to do. If it was not, sign "
                "in, change your password and contact the site's team.",
                provider=label,
                account=identity.provider_username or identity.provider_id,
            ),
        )
        return True

    def mail_owner(self, user, provider, subject: str, body: str) -> bool:
        """Tell the owner of ``user`` what happened to its sign-in
        providers, at the address the account has. Nothing for an account
        without one. Returns whether a mail went."""
        if not getattr(user, "email", None):
            return False
        return _mail(user.email, subject, body, provider)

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
        """The providers the account with this email signs in with, by the
        name people know them by.

        Empty for an unknown address and for an account without a linked
        provider.
        """
        if not email:
            return []
        user = _account_with(email)
        if not user:
            return []
        return sorted(
            {_label(i.provider) for i in self.repository.get_all_by_user(user.id)}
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


def _mail(email: str, subject: str, body: str, provider) -> bool:
    """Send a mail of the flow through the product's MailService. Whoever
    waits for it is answered all the same, so a mail that cannot go is
    only logged."""
    name = getattr(provider, "name", None) or "provider"
    if "MailService" not in get_all_services(current_app):
        current_app.logger.warning(
            "No MailService, so a mail about a %s sign-in was not sent", name
        )
        return False
    try:
        return bool(service_proxy("MailService").send(email, subject, body))
    except Exception:
        current_app.logger.exception("Could not send a mail about a %s sign-in", name)
        return False


def _account_with(email: str):
    """The account the address belongs to, compared the way auth's login
    compares it: by the canonical address from auth 1.22 (so an accented
    look-alike finds nothing), under the column's collation before it."""
    from splent_io.splent_feature_auth.repositories import UserRepository

    repo = UserRepository()
    if hasattr(repo, "find_by_email"):
        return repo.find_by_email(email)
    return User.query.filter_by(email=email.strip()).first()


def _label(provider: str) -> str:
    """The name people know a provider by, from its registration, or the
    stored key in capitals for one no feature registers any more."""
    registered = oauth_provider(provider)
    return registered.label if registered else provider.upper()


def _proof(provider_email: str | None, account_email: str | None) -> str | None:
    """The provider's verified address, kept only when it is the account's
    own: the proof that address was verified, never a second one."""
    if not provider_email or not account_email:
        return None
    if provider_email.strip().lower() != account_email.strip().lower():
        return None
    return provider_email


def _save_profile(user, form) -> None:
    """Write the profile fields of ``form`` onto the new account's profile,
    the way profile's edit page does.

    profile made the profile on user-registered, with the name and surname.
    The fields other features registered with profile (academic_profile's
    affiliation) are saved here, onto the columns those features added.
    """
    profiles = UserProfileService()
    values = profile_values(form)
    if not values:
        return
    profile = profiles.get_or_create_by_user_id(user.id)
    profiles.update(profile.id, **values)


def _discard(user) -> None:
    """Remove an account opened for a sign-in that turned out to be linked
    already, with its profile, so no second account is left behind."""
    try:
        profile = UserProfileService().get_by_user_id(user.id)
        if profile is not None:
            UserProfileService().delete(profile.id)
        authentication_service.delete_account(user)
    except Exception:
        current_app.logger.exception(
            "Could not remove account %s, opened twice for one sign-in", user.id
        )
