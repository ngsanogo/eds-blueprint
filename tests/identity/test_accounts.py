from __future__ import annotations

import stat
from pathlib import Path

import pytest

from eds.cli import CANNOT_RUN, OK, main
from eds.entitlements.profiles import Profiles, platform_profiles
from eds.identity import policy
from eds.identity.accounts import (
    IDENTITY_MANAGER,
    MANAGER_ROLES,
    TEMPORARY_PASSWORD_LENGTH,
    AccountConflictError,
    assert_exclusive,
    common_passwords,
    groups_conflict,
    identifying_groups,
    needs_password_renewal,
    opens_identities,
    opens_research_data,
    privileged_groups,
    research_groups,
    temporary_password,
    temporary_password_actions,
)
from eds.identity.realm import password_policy, realm


@pytest.fixture
def shipped() -> Profiles:
    return platform_profiles()


def test_identity_manager_is_a_profile_that_opens_no_data(shipped: Profiles) -> None:
    manager = shipped.profile(IDENTITY_MANAGER)
    assert manager.data == frozenset()
    assert not opens_identities(manager)
    assert not opens_research_data(manager)


def test_no_account_holds_identifying_and_research_profiles_together(shipped: Profiles) -> None:
    identifying = identifying_groups(shipped)
    research = research_groups(shipped)
    assert identifying == frozenset({"reidentification"})
    assert "warehouse-steward" in research
    assert "project-member" in research
    assert groups_conflict(identifying | research, shipped)
    assert not groups_conflict(identifying, shipped)
    assert not groups_conflict(research, shipped)
    assert_exclusive(frozenset({"reidentification", "administrator"}), shipped)
    with pytest.raises(AccountConflictError, match="two accounts"):
        assert_exclusive(frozenset({"reidentification", "warehouse-steward"}), shipped)


def test_a_temporary_password_must_be_changed() -> None:
    assert temporary_password_actions() == ("UPDATE_PASSWORD",)


def test_a_temporary_password_is_one_the_provider_accepts_and_is_never_the_same() -> None:
    drawn = {temporary_password() for _ in range(50)}
    assert len(drawn) == 50
    for password in drawn:
        assert len(password) >= policy.PASSWORD_LENGTH
        assert any(character.isupper() for character in password)
        assert any(character.islower() for character in password)
        assert any(character.isdigit() for character in password)
        # Read out or copied once: no character to mistake for another.
        assert not set(password) & set("IOl01")
        assert password not in common_passwords()


def test_the_command_writes_a_temporary_password_for_its_owner_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """It never shows on a screen, in a log or in a terminal recorded as root."""
    handed = tmp_path / "alice-martin.password"
    assert main(["identity", "temporary-password", "--out", str(handed)]) == OK
    written = handed.read_text(encoding="utf-8")
    assert written.endswith("\n")
    assert len(written.strip()) == TEMPORARY_PASSWORD_LENGTH
    assert stat.S_IMODE(handed.stat().st_mode) == 0o600
    printed = capsys.readouterr().out
    assert written.strip() not in printed
    assert str(handed) in printed

    # Written again, it is replaced whole, still for its owner alone.
    handed.chmod(0o644)
    assert main(["identity", "temporary-password", "--out", str(handed)]) == OK
    assert handed.read_text(encoding="utf-8") != written
    assert stat.S_IMODE(handed.stat().st_mode) == 0o600
    assert [entry.name for entry in tmp_path.iterdir()] == [handed.name]

    assert main(["identity", "temporary-password", "--out", str(tmp_path / "gone" / "x")]) == (
        CANNOT_RUN
    )
    assert "cannot write" in capsys.readouterr().err


def test_common_passwords_meet_the_length_rules_and_are_in_the_policy() -> None:
    refused = common_passwords()
    assert len(refused) >= 10
    for password in refused:
        assert len(password) >= policy.PASSWORD_LENGTH
        assert any(character.isupper() for character in password)
        assert any(character.islower() for character in password)
        assert any(character.isdigit() for character in password)
    assert f"passwordBlacklist({policy.DENYLIST_FILE})" in password_policy()


def test_administration_passwords_renew_on_a_schedule(shipped: Profiles) -> None:
    assert privileged_groups(shipped) == frozenset({"administrator", IDENTITY_MANAGER})
    assert policy.ADMINISTRATOR_PASSWORD_DAYS == 365
    assert needs_password_renewal(
        groups=frozenset({"administrator"}),
        password_age_days=policy.ADMINISTRATOR_PASSWORD_DAYS,
        profiles=shipped,
    )
    assert not needs_password_renewal(
        groups=frozenset({"administrator"}),
        password_age_days=policy.ADMINISTRATOR_PASSWORD_DAYS - 1,
        profiles=shipped,
    )
    assert not needs_password_renewal(
        groups=frozenset({"project-member"}),
        password_age_days=policy.ADMINISTRATOR_PASSWORD_DAYS + 10,
        profiles=shipped,
    )
    assert not needs_password_renewal(
        groups=frozenset({"administrator"}), password_age_days=None, profiles=shipped
    )


def test_the_realm_names_who_manages_accounts_and_who_renews(shipped: Profiles) -> None:
    given = realm(shipped, "https://reidentification.example.org")
    assert given["identity_manager"] == IDENTITY_MANAGER
    assert set(given["manager_roles"]) == MANAGER_ROLES
    assert set(given["privileged_groups"]) == privileged_groups(shipped)
    assert given["administrator_password_days"] == policy.ADMINISTRATOR_PASSWORD_DAYS
    assert given["common_passwords_file"] == policy.DENYLIST_FILE
