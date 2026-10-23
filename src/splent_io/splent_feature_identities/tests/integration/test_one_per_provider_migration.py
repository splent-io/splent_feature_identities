"""identities0002 against the test database, up and down.

Each test rebuilds external_identity as the first revision left it (with
its email column), fills it, and runs the migration's upgrade and
downgrade on it the way Alembic does. The tables go back to what the
models say when the test ends.
"""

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
UNIQUE = "uq_external_identity_user_provider"
CREATED = datetime(2024, 5, 1, 12, 0, 0)


def _load(filename):
    spec = importlib.util.spec_from_file_location(
        f"{filename[:-3]}_under_test", VERSIONS / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIRST = _load("03e492846d6d_splent_feature_identities.py")
MIGRATION = _load("identities0002_one_per_provider.py")


def _run(module, step):
    # The ORM session lets go of the table first, or MariaDB makes the
    # ALTER wait for it.
    db.session.remove()
    with db.engine.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(module, step)()
        connection.commit()


def _columns():
    return {c["name"] for c in sa.inspect(db.engine).get_columns(TABLE)}


def _unique_constraints():
    return {u["name"] for u in sa.inspect(db.engine).get_unique_constraints(TABLE)}


def _rows():
    with db.engine.connect() as connection:
        return [
            dict(row._mapping)
            for row in connection.execute(sa.text(f"SELECT * FROM {TABLE} ORDER BY id"))
        ]


def _insert(**values):
    values = {"created_at": CREATED, "provider_username": None, **values}
    names = ", ".join(values)
    marks = ", ".join(f":{name}" for name in values)
    with db.engine.begin() as connection:
        connection.execute(
            sa.text(f"INSERT INTO {TABLE} ({names}) VALUES ({marks})"), values
        )


@pytest.fixture
def legacy_table(test_app):
    """external_identity as revision 03e492846d6d created it, and two
    accounts to link: Ada and Linus."""
    with test_app.app_context():
        _reset_db()
        ada = UserRepository().create(
            email="ada@example.com", password="secret-123456", active=True
        )
        linus = UserRepository().create(
            email="linus@example.com", password="secret-123456", active=True
        )
        accounts = {"ada": ada.id, "linus": linus.id}
        db.session.remove()
        with db.engine.begin() as connection:
            connection.execute(sa.text(f"DROP TABLE {TABLE}"))
        _run(FIRST, "upgrade")
        yield accounts
        _reset_db()


def test_the_upgrade_keeps_every_link(legacy_table):
    ada, linus = legacy_table["ada"], legacy_table["linus"]
    _insert(
        user_id=ada,
        provider="orcid",
        provider_id="0000-0002-1825-0097",
        provider_username="0000-0002-1825-0097",
        email="typed@example.com",
    )
    _insert(
        user_id=ada,
        provider="github",
        provider_id="10",
        provider_username="ada",
        email="ada@example.com",
    )
    _insert(
        user_id=linus,
        provider="github",
        provider_id="11",
        provider_username="torvalds",
        email="other@example.com",
    )

    _run(MIGRATION, "upgrade")

    rows = _rows()
    assert [(r["user_id"], r["provider"], r["provider_id"]) for r in rows] == [
        (ada, "orcid", "0000-0002-1825-0097"),
        (ada, "github", "10"),
        (linus, "github", "11"),
    ]
    assert [r["provider_username"] for r in rows] == [
        "0000-0002-1825-0097",
        "ada",
        "torvalds",
    ]
    assert all(r["created_at"] == CREATED for r in rows)


def test_the_email_column_gives_way_to_the_proof_of_a_verified_address(
    legacy_table,
):
    ada, linus = legacy_table["ada"], legacy_table["linus"]
    # Typed by hand on ORCID's email step: verified by nobody.
    _insert(
        user_id=ada,
        provider="orcid",
        provider_id="0000-0002-1825-0097",
        email="ada@example.com",
    )
    # GitHub's verified address, and the account's own.
    _insert(user_id=ada, provider="github", provider_id="10", email="Ada@Example.com")
    # GitHub's verified address, but not the one the account uses.
    _insert(
        user_id=linus, provider="github", provider_id="11", email="other@example.com"
    )

    _run(MIGRATION, "upgrade")

    assert "email" not in _columns()
    assert "provider_email_verified" in _columns()
    assert [r["provider_email_verified"] for r in _rows()] == [
        None,
        "Ada@Example.com",
        None,
    ]


def test_after_the_upgrade_an_account_links_one_account_of_each_provider(
    legacy_table,
):
    ada = legacy_table["ada"]
    _insert(user_id=ada, provider="github", provider_id="10")
    _run(MIGRATION, "upgrade")

    assert UNIQUE in _unique_constraints()
    with pytest.raises(IntegrityError):
        _insert(user_id=ada, provider="github", provider_id="12")
    # Another provider is another matter.
    _insert(user_id=ada, provider="orcid", provider_id="0000-0002-1825-0097")
    assert len(_rows()) == 2


def test_an_account_with_two_of_one_provider_stops_the_upgrade_untouched(
    legacy_table,
):
    ada = legacy_table["ada"]
    _insert(user_id=ada, provider="github", provider_id="10", email="ada@example.com")
    _insert(user_id=ada, provider="github", provider_id="12", email="ada@example.com")
    before = _rows()

    with pytest.raises(MIGRATION.OnePerProviderRefused) as refusal:
        _run(MIGRATION, "upgrade")

    assert f"user {ada}, github: 10, 12" in str(refusal.value)
    assert "email" in _columns()
    assert "provider_email_verified" not in _columns()
    assert UNIQUE not in _unique_constraints()
    assert _rows() == before


def test_the_downgrade_brings_the_email_column_back(legacy_table):
    ada, linus = legacy_table["ada"], legacy_table["linus"]
    _insert(user_id=ada, provider="github", provider_id="10", email="ada@example.com")
    _insert(
        user_id=linus,
        provider="orcid",
        provider_id="0000-0002-1825-0097",
        email="typed@example.com",
    )
    _run(MIGRATION, "upgrade")

    _run(MIGRATION, "downgrade")

    assert "email" in _columns()
    assert "provider_email_verified" not in _columns()
    assert UNIQUE not in _unique_constraints()
    # What provider_email_verified held. The typed ORCID address was
    # dropped by the upgrade and does not come back.
    assert [(r["provider_id"], r["email"]) for r in _rows()] == [
        ("10", "ada@example.com"),
        ("0000-0002-1825-0097", None),
    ]
    # The first revision allowed two of one provider, and so does the table.
    _insert(user_id=ada, provider="github", provider_id="12")


def test_the_migration_runs_up_down_and_up_again(legacy_table):
    ada = legacy_table["ada"]
    _insert(user_id=ada, provider="github", provider_id="10", email="ada@example.com")

    _run(MIGRATION, "upgrade")
    _run(MIGRATION, "downgrade")
    _run(MIGRATION, "upgrade")

    assert UNIQUE in _unique_constraints()
    assert [r["provider_email_verified"] for r in _rows()] == ["ada@example.com"]


def test_the_upgraded_table_is_the_one_the_model_describes(legacy_table):
    _run(MIGRATION, "upgrade")

    from splent_io.splent_feature_identities.models import ExternalIdentity

    assert _columns() == {c.name for c in ExternalIdentity.__table__.columns}
    assert {"uq_provider_id", UNIQUE} <= _unique_constraints()
