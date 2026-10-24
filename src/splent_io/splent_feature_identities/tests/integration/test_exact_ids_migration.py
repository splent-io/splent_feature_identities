"""identities0003_exact_ids against the test database, up and down."""

import importlib.util
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from splent_framework.db import db
from splent_framework.fixtures.fixtures import _reset_db
from sqlalchemy.exc import IntegrityError

from splent_io.splent_feature_auth.repositories import UserRepository

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
TABLE = "external_identity"
CREATED = datetime(2024, 5, 1, 12, 0, 0)
UPPER = "0000-0002-1825-009X"
LOWER = "0000-0002-1825-009x"


def _load(filename):
    spec = importlib.util.spec_from_file_location(
        f"{filename[:-3]}_under_test", VERSIONS / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = _load("identities0003_exact_ids.py")


def _run(step):
    # The ORM session lets go of the table first, or MariaDB makes the
    # ALTER wait for it.
    db.session.remove()
    with db.engine.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(MIGRATION, step)()
        connection.commit()


def _collations():
    with db.engine.connect() as connection:
        return dict(
            connection.execute(
                sa.text(
                    "SELECT COLUMN_NAME, COLLATION_NAME FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table "
                    "AND COLUMN_NAME IN ('provider', 'provider_id')"
                ),
                {"table": TABLE},
            ).all()
        )


def _insert(user_id, provider, provider_id):
    with db.engine.begin() as connection:
        connection.execute(
            sa.text(
                f"INSERT INTO {TABLE} (user_id, provider, provider_id, created_at) "
                "VALUES (:user_id, :provider, :provider_id, :created_at)"
            ),
            {
                "user_id": user_id,
                "provider": provider,
                "provider_id": provider_id,
                "created_at": CREATED,
            },
        )


def test_ids_compare_exactly_and_come_back(test_app):
    assert len(MIGRATION.revision) <= 32
    assert MIGRATION.down_revision == "identities0002_one_per_provider"
    with test_app.app_context():
        _reset_db()
        try:
            ada = (
                UserRepository()
                .create(email="ada@example.com", password="secret-123456", active=True)
                .id
            )
            linus = (
                UserRepository()
                .create(
                    email="linus@example.com", password="secret-123456", active=True
                )
                .id
            )
            with db.engine.connect() as connection:
                table = MIGRATION.table_collation(connection)
            if table == MIGRATION.EXACT:
                pytest.skip("the test database already compares bytes")

            # The shape identities 0.4 leaves: the table's collation, whose
            # key takes two ids that differ in case for one.
            _run("downgrade")
            assert _collations() == {"provider": table, "provider_id": table}
            _insert(ada, "orcid", UPPER)
            with pytest.raises(IntegrityError):
                _insert(linus, "orcid", LOWER)

            _run("upgrade")
            assert _collations() == {
                "provider": "utf8mb4_bin",
                "provider_id": "utf8mb4_bin",
            }
            _insert(linus, "orcid", LOWER)

            # Back, the old key would take the two for one: the downgrade
            # names them and leaves the table as it is.
            with pytest.raises(MIGRATION.IdentitiesClash, match="uq_provider_id"):
                _run("downgrade")
            assert set(_collations().values()) == {"utf8mb4_bin"}

            with db.engine.begin() as connection:
                connection.execute(
                    sa.text(f"DELETE FROM {TABLE} WHERE provider_id = :id"),
                    {"id": LOWER},
                )
            _run("downgrade")
            assert _collations() == {"provider": table, "provider_id": table}

            _run("upgrade")
            assert set(_collations().values()) == {"utf8mb4_bin"}
        finally:
            _reset_db()


def test_the_downgrade_sees_one_account_linking_a_provider_twice(test_app):
    """Under the old collation "orcid" and "ORCID" are one provider."""
    with test_app.app_context():
        _reset_db()
        try:
            ada = (
                UserRepository()
                .create(email="ada@example.com", password="secret-123456", active=True)
                .id
            )
            with db.engine.connect() as connection:
                if MIGRATION.table_collation(connection) == MIGRATION.EXACT:
                    pytest.skip("the test database already compares bytes")
            _insert(ada, "orcid", UPPER)
            _insert(ada, "ORCID", "0000-0001-5109-3700")

            with pytest.raises(
                MIGRATION.IdentitiesClash, match="uq_external_identity_user_provider"
            ):
                _run("downgrade")
        finally:
            _reset_db()
