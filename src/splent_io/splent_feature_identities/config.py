"""
identities feature configuration.

Injects environment variables into Flask app.config. The defaults are
declared in [tool.splent.config] of pyproject.toml, where a product
overrides them.

[tool.splent.config_schema] declares each one's type. A framework that
reads it (1.22.0 and later) resolves them itself right after inject_config,
so a value of the wrong type stops the start there instead of keeping the
default below, and the product's value reaches app.config as written. An
older one leaves them to this module.
"""

import logging
import os

logger = logging.getLogger(__name__)

#: Seconds to wait for a provider when OAUTH_TIMEOUT says nothing usable.
DEFAULT_OAUTH_TIMEOUT = 10


def inject_config(app):
    password_hint = os.getenv("EXTERNAL_LOGIN_PASSWORD_HINT", "")

    app.config.update(
        {
            # Under a wrong password on the login page, name the providers
            # the account signs in with. Off unless the product asks for it,
            # because the hint tells whoever types an address that an
            # account exists for it and how it signs in.
            "EXTERNAL_LOGIN_PASSWORD_HINT": password_hint.strip().lower()
            in ("1", "true", "yes"),
            # The address people reach the site at. Every provider's callback
            # is built on it, so it matches the one registered with the
            # provider whatever Host header a request carries.
            "OAUTH_REDIRECT_BASE_URL": base_url(
                os.getenv("OAUTH_REDIRECT_BASE_URL", "")
            ),
            "OAUTH_TIMEOUT": timeout(os.getenv("OAUTH_TIMEOUT", "")),
        }
    )


def base_url(raw: str) -> str:
    """An http(s) address without its trailing slash, or "" to build the
    callback from the request. Anything else is ignored with a warning,
    since a callback built on it would never match the registered one."""
    value = (raw or "").strip().rstrip("/")
    if not value:
        return ""
    if not value.startswith(("https://", "http://")):
        logger.warning(
            "OAUTH_REDIRECT_BASE_URL=%r is not an http(s) address, so the "
            "provider callbacks are built from the request instead",
            raw,
        )
        return ""
    return value


def timeout(raw: str) -> float:
    """OAUTH_TIMEOUT in seconds, the default when it is empty or not a
    positive number."""
    try:
        value = float((raw or "").strip())
    except ValueError:
        return DEFAULT_OAUTH_TIMEOUT
    return value if value > 0 else DEFAULT_OAUTH_TIMEOUT
