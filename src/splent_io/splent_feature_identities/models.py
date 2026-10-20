from datetime import datetime

import pytz
from splent_framework.db import db


class ExternalIdentity(db.Model):
    """An account on a sign-in provider (ORCID, GitHub…) linked to a user.

    The table keeps the name and columns of the application this feature was
    ported from, so an existing database carries over as is. Each provider
    feature writes its own rows; this feature only reads and removes them.
    """

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    provider = db.Column(db.String(50), nullable=False)
    provider_id = db.Column(db.String(256), nullable=False)
    provider_username = db.Column(db.String(256), nullable=True)
    email = db.Column(db.String(256), nullable=True)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )

    user = db.relationship(
        "User",
        backref=db.backref("external_identities", cascade="all, delete-orphan"),
    )

    __table_args__ = (
        db.UniqueConstraint("provider", "provider_id", name="uq_provider_id"),
    )

    def __repr__(self):
        return f"ExternalIdentity<{self.provider}:{self.provider_id}>"
