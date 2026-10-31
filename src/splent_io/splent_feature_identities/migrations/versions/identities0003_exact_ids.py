"""Who a provider account is compares exactly (DM-15, ID-2).

``provider`` and ``provider_id`` kept the table's collation,
utf8mb4_unicode_ci in a SPLENT product, which ignores case, accents and
width. So the keys took two provider accounts whose ids differ only in case
for one (uq_provider_id), and a lookup by id found the other one: an id is
the provider's, and the provider tells them apart. Both columns go under
utf8mb4_bin, the comparison auth makes of addresses.

Only MariaDB and MySQL have collations. Elsewhere it changes nothing.

THE IDENTITIES THAT EXIST keep their ids: two ids the old collation told
apart are told apart by this one too.

THE DOWNGRADE puts both columns back under the table's collation, what they
were created with. Two identities that collation takes for one, under
either key (the same provider and id, or one account and provider), cannot
both stay: the downgrade stops before touching the table and names them,
so somebody decides which link stays.

Revision ID: identities0003_exact_ids
Revises: identities0002_one_per_provider
"""

import sys

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "identities0003_exact_ids"
down_revision = "identities0002_one_per_provider"
branch_labels = None
depends_on = None

TABLE = "external_identity"
EXACT = "utf8mb4_bin"
# The columns that say who a provider account is, with their lengths.
COLUMNS = {"provider": 50, "provider_id": 256}
# The keys they are part of, by the columns each groups on.
KEYS = {
    "uq_provider_id": ("provider", "provider_id"),
    "uq_external_identity_user_provider": ("user_id", "provider"),
}


class IdentitiesClash(Exception):
    """The downgrade cannot put the ids back under the old collation.

    Not a RuntimeError: Flask-Migrate sends those to a logger Alembic's
    logging configuration disables, and splent db:downgrade would only say
    that something failed.
    """


def _has_collations(bind) -> bool:
    return bind.dialect.name in ("mysql", "mariadb")


def table_collation(bind) -> str:
    """The collation the table was created with, which the columns had."""
    return bind.execute(
        sa.text(
            "SELECT TABLE_COLLATION FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"
        ),
        {"table": TABLE},
    ).scalar_one()


def clashes_under(bind, collation: str) -> dict[str, list[list[int]]]:
    """By key, the ids of the identities ``collation`` takes for one row of
    it, a list for each."""
    found = {}
    for key, columns in KEYS.items():
        grouped = ", ".join(
            f"{column} COLLATE {collation}" if column in COLUMNS else column
            for column in columns
        )
        # The table, its columns and the collation are this migration's constants.
        rows = bind.execute(
            sa.text(  # splent: allow sql-from-string
                f"SELECT GROUP_CONCAT(id ORDER BY id) FROM {TABLE} "
                f"GROUP BY {grouped} HAVING COUNT(*) > 1"
            )
        ).scalars()
        groups = [[int(i) for i in ids.split(",")] for ids in rows]
        if groups:
            found[key] = groups
    return found


def _type(length: int, collation: str):
    charset = collation.split("_", 1)[0]
    return mysql.VARCHAR(length, charset=charset, collation=collation)


def _set(collation: str, before: str | None) -> None:
    for column, length in COLUMNS.items():
        op.alter_column(
            TABLE,
            column,
            existing_type=_type(length, before) if before else sa.String(length),
            type_=_type(length, collation),
            existing_nullable=False,
        )


def upgrade():
    bind = op.get_bind()
    if not _has_collations(bind):
        return
    _set(EXACT, None)


def downgrade():
    bind = op.get_bind()
    if not _has_collations(bind):
        return
    collation = table_collation(bind)
    # Decided before the first ALTER, which MariaDB commits on its own.
    clashes = clashes_under(bind, collation)
    if clashes:
        listed = "; ".join(
            f"{key}: identities {', '.join(str(i) for i in ids)}"
            for key, groups in sorted(clashes.items())
            for ids in groups
        )
        message = (
            f"identities0003_exact_ids cannot put {TABLE} back under "
            f"{collation}, which takes these for one: {listed}. Decide which "
            f"link stays, delete the others from {TABLE}, then run the "
            "downgrade again."
        )
        print(message, file=sys.stderr)
        raise IdentitiesClash(message)
    _set(collation, EXACT)
