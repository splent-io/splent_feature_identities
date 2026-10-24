"""The registry every sign-in provider joins.

A provider feature (orcid, github) describes itself once, with an
OAuthProvider, and registers it from its init_feature::

    register_oauth_provider(app, OAuthProvider(name="myprovider", ...))

identities then runs the same round trip for every provider (flow.py):
sending people to the provider, the callback, signing in to the linked
account, linking from inside an account and opening a new one. A provider
keeps what only it knows: its endpoints and scope, where its client id and
secret are configured, and how to read who signed in from its API
(``fetch_account``).

Authlib keeps a single registry per app in app.extensions, so every
provider's client goes on the same one (oauth_for) instead of an OAuth(app)
of its own, which would replace the first.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from authlib.integrations.flask_client import OAuth
from flask import current_app, url_for
from flask_babel import gettext as _

from splent_io.splent_feature_identities.config import DEFAULT_OAUTH_TIMEOUT

_EXTENSION = "authlib.integrations.flask_client"
# The OAuthProvider of every registered provider, by name, in app.extensions.
_PROVIDERS = "splent_feature_identities.providers"


def oauth_for(app) -> OAuth:
    oauth = app.extensions.get(_EXTENSION)
    if oauth is None:
        oauth = OAuth(app)
    return oauth


class ProviderError(Exception):
    """The provider could not say who signed in. The message is for the
    person, already in their language."""


@dataclass(frozen=True)
class ProviderAccount:
    """Who signed in, as the provider tells it.

    ``provider_id`` is the provider's own id for the account (an ORCID iD,
    GitHub's numeric id), as text. ``username`` is what people know the
    account by (the iD again, the GitHub login). ``email`` is an address the
    provider says it verified, and None when it verified none: an address
    the person types is never one. ``details`` is what the provider says
    about the person, by the name of the profile field it fills in (name,
    surname, affiliation), to start the form a new account is opened with.
    """

    provider_id: str
    username: str | None = None
    email: str | None = None
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class OAuthProvider:
    """A sign-in provider, as its feature describes it.

    ``name`` is the key in the registry, in the URLs and in
    external_identity.provider ("orcid"); ``label`` is what people read
    ("ORCID"). ``callback_endpoint`` is the provider feature's route that
    calls flow.finish, whose address is the callback registered with the
    provider. ``client_id_setting`` and ``client_secret_setting`` name the
    app.config keys that hold the credentials. ``fetch_account(client,
    token)`` returns a ProviderAccount or raises ProviderError.
    ``account_url(identity)``, when given, is where the linked account can be
    seen on the provider's site.
    """

    name: str
    label: str
    authorize_url: str
    access_token_url: str
    callback_endpoint: str
    client_id_setting: str
    client_secret_setting: str
    fetch_account: Callable[[Any, dict], ProviderAccount]
    scope: str = ""
    api_base_url: str | None = None
    client_kwargs: dict = field(default_factory=dict)
    account_url: Callable[[Any], str | None] | None = None


def register_oauth_provider(app, provider: OAuthProvider) -> None:
    """Put ``provider`` on the product's registry, once per app.

    Its client is registered with the credentials the settings it names
    hold, and with OAUTH_TIMEOUT on every request it makes. Without both
    credentials it is registered all the same, the app logs a warning, and
    whoever tries to sign in with it is told it is not available here.
    """
    client_kwargs = {
        "default_timeout": app.config.get("OAUTH_TIMEOUT") or DEFAULT_OAUTH_TIMEOUT,
        **provider.client_kwargs,
    }
    if provider.scope:
        client_kwargs["scope"] = provider.scope
    oauth_for(app).register(
        name=provider.name,
        client_id=app.config.get(provider.client_id_setting) or None,
        client_secret=app.config.get(provider.client_secret_setting) or None,
        authorize_url=provider.authorize_url,
        access_token_url=provider.access_token_url,
        api_base_url=provider.api_base_url,
        client_kwargs=client_kwargs,
    )
    app.extensions.setdefault(_PROVIDERS, {})[provider.name] = provider
    if not is_configured(provider, app):
        app.logger.warning(
            "%s/%s not configured; signing in with %s is off",
            provider.client_id_setting,
            provider.client_secret_setting,
            provider.label,
        )


def oauth_providers(app=None) -> dict[str, OAuthProvider]:
    """Every registered provider, by name."""
    app = app or current_app
    return dict(app.extensions.get(_PROVIDERS, {}))


def oauth_provider(name: str, app=None) -> OAuthProvider | None:
    """The registered provider called ``name``, or None."""
    return oauth_providers(app).get(name)


def oauth_client(name: str, app=None):
    """The Authlib client of the registered provider called ``name``."""
    return oauth_for(app or current_app).create_client(name)


def is_configured(provider: OAuthProvider, app=None) -> bool:
    """Whether the product set both credentials of ``provider``."""
    config = (app or current_app).config
    return bool(
        config.get(provider.client_id_setting)
        and config.get(provider.client_secret_setting)
    )


def callback_url(provider: OAuthProvider) -> str:
    """Where ``provider`` sends people back to, the address registered with it.

    Built on OAUTH_REDIRECT_BASE_URL when the product sets it, and from the
    request otherwise, which behind a reverse proxy only carries the
    address people used when the app trusts the proxy
    (SPLENT_TRUSTED_PROXIES).
    """
    return public_url(provider.callback_endpoint)


def public_url(endpoint: str, **values) -> str:
    """The full address of ``endpoint``, on OAUTH_REDIRECT_BASE_URL when the
    product sets it and from the request otherwise (see callback_url). A
    link that leaves the site, to a provider or in a mail, is built here."""
    # Without its trailing slash, as config.base_url writes it: a framework
    # that reads [tool.splent.config_schema] puts the product's value in
    # app.config as written, after inject_config.
    base = (current_app.config.get("OAUTH_REDIRECT_BASE_URL") or "").strip()
    base = base.rstrip("/")
    if base:
        return base + url_for(endpoint, **values)
    return url_for(endpoint, _external=True, **values)


def fetch_json(client, provider: OAuthProvider, path: str, token):
    """GET ``path`` on the provider's API with ``token``, as JSON.

    Raises ProviderError, with a message for the person, when the provider
    cannot be reached, is rate limiting, answers with an error or answers
    something that is not JSON. What went wrong goes to the log.
    """
    try:
        response = client.get(path, token=token)
    except Exception as exc:
        current_app.logger.warning("%s: GET %s failed: %s", provider.label, path, exc)
        raise ProviderError(
            _(
                "Could not reach %(provider)s. Please try again.",
                provider=provider.label,
            )
        ) from exc

    status = getattr(response, "status_code", None)
    if status == 429:
        current_app.logger.warning("%s: GET %s was rate limited", provider.label, path)
        raise ProviderError(
            _(
                "%(provider)s is rate limiting requests. Please try again in a minute.",
                provider=provider.label,
            )
        )
    if status != 200:
        current_app.logger.warning(
            "%s: GET %s answered %s", provider.label, path, status
        )
        raise ProviderError(_unexpected(provider))
    try:
        return response.json()
    except ValueError as exc:
        current_app.logger.warning(
            "%s: GET %s answered something that is not JSON", provider.label, path
        )
        raise ProviderError(_unexpected(provider)) from exc


def _unexpected(provider: OAuthProvider) -> str:
    return _(
        "%(provider)s did not answer as expected. Please try again.",
        provider=provider.label,
    )
