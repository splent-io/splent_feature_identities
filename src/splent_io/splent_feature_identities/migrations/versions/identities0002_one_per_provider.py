"""One identity per provider and account, and no second copy of the address.

external_identity becomes the one record of who signs in with which
provider account, which the orcid and github tables also kept until their
own migrations fold them into it (orcid0002, github0002).

- UNIQUE(user_id, provider). An account links one ORCID iD and one GitHub
  account at most, a rule that until now only held by accident (the github
  table's unique profile_id). The migration stops before touching anything
  when the table already breaks it, and names the rows, so an operator
  decides which link stays.
- The email column goes. It kept the address a provider gave or, for ORCID,
  the one the person typed, and nothing ever updated it. It is replaced by
  provider_email_verified, the proof that the account's own address was
  verified by the provider. GitHub only hands out verified addresses, so a
  GitHub row keeps its address there when it is the account's (user.email,
  compared without case). One that is not the account's was never more
  than a stale copy, and goes. The ORCID ones were typed by hand and
  verified by nobody, so they go too: the account's address is in
  user.email.

The downgrade puts the email column back with what provider_email_verified
held. The addresses the upgrade dropped are not brought back.

Revision ID: identities0002_one_per_provider
Revises: 03e492846d6d
"""

import sys

import sqlalchemy as sa
from alembic import op

revision = "identities0002_one_per_provider"
down_revision = "03e492846d6d"
branch_labels = None
depends_on = None

TABLE = "external_identity"
UNIQUE = "uq_external_identity_user_provider"
# The index MySQL and MariaDB create for the foreign key on user_id, which
# they drop on their own once the unique constraint above can serve it.
FK_INDEX = "user_id"
# The only provider whose addresses were verified by the provider itself.
VERIFIED_PROVIDERS = ("github",)


class OnePerProviderRefused(Exception):
    """An account already links two accounts of the same provider.

    Deliberately not a RuntimeError. Flask-Migrate catches RuntimeError and
    sends it to a logger that Alembic's logging configuration disables, so
    splent db:upgrade would only report a generic failure.
    """


def duplicates(rows) -> dict[tuple[int, str], list[str]]:
    """The (user_id, provider) pairs that hold more than one identity, with
    the provider ids of each. ``rows`` are (user_id, provider, provider_id).
    """
    seen: dict[tuple[int, str], list[str]] = {}
    for user_id, provider, provider_id in rows:
        seen.setdefault((user_id, provider), []).append(provider_id)
    return {pair: ids for pair, ids in seen.items() if len(ids) > 1}


def refusal(found: dict[tuple[int, str], list[str]]) -> str:
    lines = [
        f"  user {user_id}, {provider}: {', '.join(sorted(ids))}"
        for (user_id, provider), ids in sorted(found.items())
    ]
    return (
        "identities0002 found accounts linked to more than one account of the "
        "same provider, which the new UNIQUE(user_id, provider) forbids:\n"
        + "\n".join(lines)
        + "\nDecide which link each account keeps, delete the others from "
        "external_identity, and run splent db:upgrade again. Nothing was changed."
    )


def proofs(rows) -> list[tuple[int, str]]:
    """The (identity id, address) pairs whose provider address is the
    account's own. ``rows`` are (identity id, provider address, account
    address)."""
    return [
        (identity_id, provider_email)
        for identity_id, provider_email, account_email in rows
        if provider_email
        and account_email
        and provider_email.strip().lower() == account_email.strip().lower()
    ]


def _identities():
    return sa.table(
        TABLE,
        sa.column("id", sa.Integer),
        sa.column("user_id", sa.Integer),
        sa.column("provider", sa.String),
        sa.column("provider_id", sa.String),
        sa.column("email", sa.String),
        sa.column("provider_email_verified", sa.String),
    )


def upgrade():
    connection = op.get_bind()
    table = _identities()
    rows = connection.execute(
        sa.select(table.c.user_id, table.c.provider, table.c.provider_id)
    ).all()
    # Decided before any DDL: MariaDB commits each ALTER on its own, so a
    # refusal after one would leave the table half migrated.
    found = duplicates(rows)
    if found:
        message = refusal(found)
        print(message, file=sys.stderr)
        raise OnePerProviderRefused(message)

    op.add_column(
        TABLE,
        sa.Column("provider_email_verified", sa.String(length=256), nullable=True),
    )
    users = sa.table("user", sa.column("id", sa.Integer), sa.column("email", sa.String))
    candidates = connection.execute(
        sa.select(table.c.id, table.c.email, users.c.email)
        .select_from(table.join(users, users.c.id == table.c.user_id))
        .where(table.c.provider.in_(VERIFIED_PROVIDERS))
        .where(table.c.email.isnot(None))
    ).all()
    for identity_id, email in proofs(candidates):
        connection.execute(
            table.update()
            .where(table.c.id == identity_id)
            .values(provider_email_verified=email)
        )
    op.drop_column(TABLE, "email")
    op.create_unique_constraint(UNIQUE, TABLE, ["user_id", "provider"])


def downgrade():
    connection = op.get_bind()
    op.add_column(TABLE, sa.Column("email", sa.String(length=256), nullable=True))
    table = _identities()
    connection.execute(
        table.update()
        .where(table.c.provider_email_verified.isnot(None))
        .values(email=table.c.provider_email_verified)
    )
    # The foreign key on user_id needs an index that starts with it, and on
    # MySQL and MariaDB the unique constraint has been that index since the
    # upgrade. Without another one in its place the constraint cannot go.
    indexes = sa.inspect(connection).get_indexes(TABLE)
    if not any(
        index["name"] != UNIQUE and index["column_names"][:1] == ["user_id"]
        for index in indexes
    ):
        op.create_index(FK_INDEX, TABLE, ["user_id"])
    op.drop_constraint(UNIQUE, TABLE, type_="unique")
    op.drop_column(TABLE, "provider_email_verified")
