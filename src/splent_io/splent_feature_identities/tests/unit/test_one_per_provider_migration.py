"""The decisions of identities0002, the migration that allows one identity
per provider and account and drops external_identity.email.

What it does to a real table is in
integration/test_one_per_provider_migration.py.
"""

import importlib.util
from pathlib import Path

FEATURE = Path(__file__).resolve().parents[2]
MIGRATION = FEATURE / "migrations" / "versions" / "identities0002_one_per_provider.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "identities0002_under_test", MIGRATION
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_it_follows_the_first_revision():
    m = _load()

    assert m.revision == "identities0002_one_per_provider"
    assert m.down_revision == "03e492846d6d"


def test_one_identity_per_provider_and_account_is_no_duplicate():
    m = _load()
    rows = [(1, "orcid", "a"), (1, "github", "1"), (2, "orcid", "b")]

    assert m.duplicates(rows) == {}


def test_two_identities_of_one_provider_on_one_account_are_found():
    m = _load()
    rows = [
        (1, "github", "10"),
        (1, "github", "11"),
        (1, "orcid", "a"),
        (2, "github", "12"),
    ]

    assert m.duplicates(rows) == {(1, "github"): ["10", "11"]}


def test_the_refusal_names_the_rows_and_what_to_do():
    m = _load()

    text = m.refusal({(7, "github"): ["11", "10"]})

    assert "user 7, github: 10, 11" in text
    assert "UNIQUE(user_id, provider)" in text
    assert "splent db:upgrade" in text
    assert "Nothing was changed" in text


def test_the_refusal_is_not_a_runtime_error():
    # Flask-Migrate swallows RuntimeError into a logger that Alembic's
    # fileConfig disables, so splent db:upgrade would only print a generic line.
    m = _load()

    assert not issubclass(m.OnePerProviderRefused, RuntimeError)


def test_only_the_accounts_own_address_is_kept_as_its_proof():
    m = _load()
    rows = [
        (1, "ada@example.com", "ada@example.com"),
        (2, "Grace@Example.com", "grace@example.com"),
        # GitHub's primary address was not the one the account used.
        (3, "other@example.com", "linus@example.com"),
        (4, None, "nobody@example.com"),
    ]

    assert m.proofs(rows) == [(1, "ada@example.com"), (2, "Grace@Example.com")]


def test_only_github_ever_verified_its_addresses():
    assert _load().VERIFIED_PROVIDERS == ("github",)
