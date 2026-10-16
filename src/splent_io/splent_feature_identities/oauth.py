"""The product's one Authlib registry.

Every sign-in provider registers its client here instead of building an
OAuth(app) of its own: Authlib keeps a single instance per app in
app.extensions, so a second one would replace the first.
"""

from authlib.integrations.flask_client import OAuth

_EXTENSION = "authlib.integrations.flask_client"


def oauth_for(app) -> OAuth:
    oauth = app.extensions.get(_EXTENSION)
    if oauth is None:
        oauth = OAuth(app)
    return oauth
