"""The form a new account is opened with after a provider sign-in.

It is profile's edit form, with every field other features registered on it
(academic_profile's affiliation, say), started with what the provider said
about the person, plus the address when the provider verified none. The
person reviews it before the account exists, so a missing surname or a name
too long for its column is fixed there instead of failing in the database.
"""

from flask_babel import lazy_gettext as _l
from wtforms import EmailField, SubmitField
from wtforms.validators import DataRequired, Email, Length

from splent_io.splent_feature_profile.forms import profile_form_class

#: Where the address sits: before the profile's own fields.
EMAIL_ORDER = 50

# The class built for the current state of profile's registry, which once
# the product has started stays the same, so it is built once.
_built: tuple[type, type] | None = None


def complete_signup_form_class():
    """profile's edit form, plus the address and a button that opens the
    account."""
    global _built
    base = profile_form_class()
    if _built is not None and _built[0] is base:
        return _built[1]
    form_class = type(
        "CompleteSignupForm",
        (base,),
        {
            # The account's column holds 256 characters.
            "email": EmailField(
                _l("Email"), validators=[DataRequired(), Email(), Length(max=256)]
            ),
            "submit": SubmitField(_l("Create account")),
            "_field_order": {**base._field_order, "email": EMAIL_ORDER},
        },
    )
    _built = (base, form_class)
    return form_class


def complete_signup_form(account):
    """The form for ``account``, a ProviderAccount, started with its details.

    Without the address field when the provider verified one: the account
    takes that one, and the person cannot swap it for an address nobody
    verified.
    """
    form = complete_signup_form_class()(data=dict(account.details))
    if account.email is not None:
        del form.email
    return form
