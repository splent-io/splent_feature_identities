from datetime import datetime

import pytz
from splent_framework.db import db
from sqlalchemy.dialects import mysql


def exact_text(length: int):
    """A string column compared byte for byte: utf8mb4_bin on MariaDB and
    MySQL, whatever collation the table was created with (DM-15). SQLite,
    which the unit tests use, compares bytes anyway."""
    return db.String(length).with_variant(
        mysql.VARCHAR(length, charset="utf8mb4", collation="utf8mb4_bin"),
        "mysql",
        "mariadb",
    )


class ExternalIdentity(db.Model):
    """An account on a sign-in provider (ORCID, GitHub…) linked to a user.

    The one record of who signs in with which provider account. The provider
    features keep no table of their own: what they show (the ORCID iD on a
    profile, the GitHub login) is read from here.

    An account links at most one account of each provider
    (uq_external_identity_user_provider), and a provider account is linked
    to one account at most (uq_provider_id).

    ``provider`` and ``provider_id`` say who the provider account is, and
    compare exactly (utf8mb4_bin, identities0003_exact_ids): under the
    table's collation, which ignores case and accents, two provider
    accounts whose ids differ only in case were one, and the second could
    neither link nor sign in.

    ``provider_email_verified`` is the address the provider said it had
    verified, kept only when it was the account's own address at the moment
    of linking: the proof that the account's address was verified, never a
    second address for the account. It stays empty for a provider that
    verifies nothing (ORCID), and for an address the person typed.
    """

    # Kept by the feature itself: not in the admin panel's generic screens.
    __admin_internal__ = True

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    provider = db.Column(exact_text(50), nullable=False)
    provider_id = db.Column(exact_text(256), nullable=False)
    provider_username = db.Column(db.String(256), nullable=True)
    provider_email_verified = db.Column(db.String(256), nullable=True)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )

    user = db.relationship(
        "User",
        backref=db.backref("external_identities", cascade="all, delete-orphan"),
    )

    __table_args__ = (
        db.UniqueConstraint("provider", "provider_id", name="uq_provider_id"),
        db.UniqueConstraint(
            "user_id", "provider", name="uq_external_identity_user_provider"
        ),
    )

    def __repr__(self):
        return f"ExternalIdentity<{self.provider}:{self.provider_id}>"
