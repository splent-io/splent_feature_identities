"""
identities feature configuration.

Injects environment variables into Flask app.config. The defaults are
declared in [tool.splent.config] of pyproject.toml, where a product
overrides them.
"""

import os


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
        }
    )
