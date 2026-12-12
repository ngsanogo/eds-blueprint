from __future__ import annotations

from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from eds.entitlements.profiles import (
    HOLD_IDENTITIES,
    DataLevel,
    Profile,
    Profiles,
    UnknownProfileError,
    Validation,
    parse_profiles,
    platform_profiles,
    render_profiles,
)
from eds.network.matrix import Zone

PERSONAL = {DataLevel.AGGREGATED, DataLevel.PSEUDONYMISED}


@pytest.fixture
def shipped() -> Profiles:
    """The list the platform ships with: read by each proof, so a bad list fails them by name."""
    return platform_profiles()


def made_up(**changes: Any) -> dict[str, Any]:
    """A profile that the rules accept, to change one thing at a time."""
    profile: dict[str, Any] = {
        "id": "reader",
        "label": "Lecteur",
        "scope": "Lit des indicateurs.",
        "zones": ["warehouse"],
        "data": ["aggregated"],
        "validated_by": "governance",
    }
    return profile | changes


def refused(**changes: Any) -> str:
    with pytest.raises(ValidationError) as error:
        Profile.model_validate(made_up(**changes))
    return str(error.value)


def test_the_profiles_are_a_closed_list_each_with_its_perimeter(shipped: Profiles) -> None:
    assert Profile.model_validate(made_up())
    ids = [profile.id for profile in shipped.profiles]
    assert len(ids) == len(set(ids))
    for profile in shipped.profiles:
        assert profile.label
        assert profile.scope
        assert profile.zones
    # Nothing outside the list is a profile, and a profile says nothing the model does not know.
    with pytest.raises(UnknownProfileError):
        shipped.profile("superuser")
    assert shipped.profile(ids[0]) is shipped.profiles[0]
    assert "Extra inputs are not permitted" in refused(may_also="read everything")
    assert "scope" in refused(scope="")
    assert "zones" in refused(zones=[])
    twice = yaml.safe_dump({"profiles": [made_up(), made_up()]})
    with pytest.raises(ValidationError, match="profile ids must be unique"):
        parse_profiles(twice)
    with pytest.raises(ValidationError):
        parse_profiles(yaml.safe_dump({"profiles": []}))


def test_each_profile_states_the_level_of_data_it_opens(shipped: Profiles) -> None:
    without = made_up()
    del without["data"]
    with pytest.raises(ValidationError, match="data"):
        Profile.model_validate(without)
    assert "data" in refused(data=["everything"])
    # A profile that opens no personal data says so.
    assert Profile.model_validate(made_up(data=[])).data == frozenset()
    stated = {profile.id: profile.data for profile in shipped.profiles}
    assert all(levels <= set(DataLevel) for levels in stated.values())
    assert stated["reidentification"] == {DataLevel.IDENTIFYING}
    assert stated["administrator"] == frozenset()


def test_no_profile_opens_identifying_and_pseudonymised_data(shipped: Profiles) -> None:
    for profile in shipped.profiles:
        if DataLevel.IDENTIFYING in profile.data:
            assert profile.data == {DataLevel.IDENTIFYING}
            assert profile.zones <= HOLD_IDENTITIES
        else:
            assert not profile.zones & HOLD_IDENTITIES
    assert any(DataLevel.IDENTIFYING in profile.data for profile in shipped.profiles)
    never_with_another = "identifying data is never opened with another level"
    assert never_with_another in refused(
        zones=["nominative"], data=["identifying", "pseudonymised"]
    )
    assert never_with_another in refused(zones=["nominative"], data=["identifying", "aggregated"])
    go_together = "identifying data and the zones that hold identities go together"
    assert go_together in refused(data=["identifying"])
    assert go_together in refused(zones=["nominative"])
    assert go_together in refused(zones=["intake"], data=["pseudonymised"])
    assert go_together in refused(zones=["nominative", "warehouse"], data=["identifying"])
    assert Profile.model_validate(made_up(zones=["intake", "nominative"], data=["identifying"]))


def test_a_profile_outside_research_opens_neither_identities_nor_a_project_space(
    shipped: Profiles,
) -> None:
    outside_research = [
        profile
        for profile in shipped.profiles
        if profile.data & PERSONAL and not profile.per_project
    ]
    assert outside_research
    for profile in outside_research:
        assert not profile.zones & {Zone.NOMINATIVE, Zone.WORKSPACES}
    assert "a workspace is opened for one project" in refused(zones=["workspaces"])
    assert "go together" in refused(zones=["warehouse", "nominative"], data=["pseudonymised"])


def test_a_project_profile_does_not_open_the_warehouse(shipped: Profiles) -> None:
    for profile in shipped.profiles:
        if profile.per_project:
            assert Zone.WAREHOUSE not in profile.zones
    assert "the warehouse stays out of reach" in refused(
        zones=["workspaces", "warehouse"], per_project=True
    )
    assert Profile.model_validate(made_up(zones=["workspaces"], per_project=True))


def test_only_those_who_see_no_data_are_validated_by_their_line_manager(shipped: Profiles) -> None:
    by_line_manager = [
        profile for profile in shipped.profiles if profile.validated_by is Validation.LINE_MANAGER
    ]
    assert [profile.id for profile in by_line_manager] == ["administrator"]
    assert "validated by the governance" in refused(validated_by="line-manager")
    assert Profile.model_validate(made_up(data=[], validated_by="line-manager"))


def test_the_dossier_lists_every_profile(shipped: Profiles) -> None:
    table = render_profiles(shipped)
    rows = [line for line in table.splitlines() if line.startswith("| ") and "`" in line]
    assert len(rows) == len(shipped.profiles)
    for profile in shipped.profiles:
        assert f"{profile.label} (`{profile.id}`)" in table
    assert "| Administration | aucune | non | Responsable hiérarchique |" in table
    assert "| Espaces de travail | agrégées, pseudonymisées | oui |" in table
    assert "| Alimentation | directement identifiantes |" in table
