"""Who a provider account is compares exactly, in the database (DM-15).

provider and provider_id kept the table's collation, which ignores case,
accents and width, so the keys took two provider accounts whose ids differ
only in case for one, and a lookup by id found the other one. Both columns
are utf8mb4_bin now.
"""

import pytest
import sqlalchemy as sa
from splent_framework.db import db
from sqlalchemy.exc import IntegrityError

from splent_io.splent_feature_auth.repositories import UserRepository
from splent_io.splent_feature_identities.services import IdentitiesService

PASSWORD = "secret-123456"
UPPER = "0000-0002-1825-009X"
LOWER = "0000-0002-1825-009x"


@pytest.fixture
def accounts(test_client, test_app):
    with test_app.app_context():
        ada = UserRepository().create(
            email="ada@example.com", password=PASSWORD, active=True
        )
        linus = UserRepository().create(
            email="linus@example.com", password=PASSWORD, active=True
        )
        yield ada.id, linus.id


def _collation(column):
    return db.session.execute(
        sa.text(
            "SELECT COLLATION_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'external_identity' "
            "AND COLUMN_NAME = :column"
        ),
        {"column": column},
    ).scalar_one()


def test_both_columns_compare_bytes(test_app, accounts):
    with test_app.app_context():
        assert _collation("provider") == "utf8mb4_bin"
        assert _collation("provider_id") == "utf8mb4_bin"


def test_ids_that_differ_in_case_are_two_provider_accounts(test_app, accounts):
    ada, linus = accounts
    with test_app.app_context():
        service = IdentitiesService()
        service.add_identity(ada, "orcid", UPPER)
        service.add_identity(linus, "orcid", LOWER)

        assert service.linked_user("orcid", UPPER).id == ada
        assert service.linked_user("orcid", LOWER).id == linus
        assert service.get_identity("orcid", "0000-0002-1825-009Y") is None


def test_the_same_id_is_still_one_provider_account(test_app, accounts):
    ada, linus = accounts
    with test_app.app_context():
        service = IdentitiesService()
        service.add_identity(ada, "github", "583231")
        with pytest.raises(IntegrityError, match="uq_provider_id"):
            service.add_identity(linus, "github", "583231")
        db.session.rollback()
