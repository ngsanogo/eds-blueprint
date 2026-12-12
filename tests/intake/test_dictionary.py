"""The data dictionary: what it holds, and what it can never be made to hold."""

from __future__ import annotations

from collections.abc import Callable
from importlib import resources
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from eds.intake.deposit import FORMAT, MANIFEST, VERSION, DeclaredTable, Manifest
from eds.intake.dictionary import (
    CATEGORIES,
    NAMES_SOMEONE,
    OPPOSITION,
    Category,
    Dictionary,
    Reaches,
    platform_dictionary,
    render_dictionary,
)
from eds.intake.values import SHAPES, WRITTEN, Kind


def raw() -> dict[str, Any]:
    source = resources.files("eds.intake").joinpath("dictionary.yaml")
    read: dict[str, Any] = yaml.safe_load(source.read_text(encoding="utf-8"))
    return read


def field(said: dict[str, Any], table: str, name: str) -> dict[str, Any]:
    fields = next(t for t in said["tables"] if t["id"] == table)["fields"]
    found: dict[str, Any] = next(f for f in fields if f["id"] == name)
    return found


def test_every_field_belongs_to_a_category_the_referentiel_authorises() -> None:
    fields = [f for table in platform_dictionary().tables for f in table.fields]
    assert {CATEGORIES[f.category].point for f in fields} == {"5.2.1.1", "5.2.1.2", "5.2.2"}
    # Every category is used: none is declared for data that does not come in.
    assert {f.category for f in fields} == set(Category)
    for category in ("genetic", "location", "free-text", "documents", "religion"):
        said = raw()
        field(said, "patient", "sexe")["category"] = category
        with pytest.raises(ValidationError, match="category"):
            Dictionary.model_validate(said)


def test_professionals_are_known_by_their_number_alone() -> None:
    professional = [
        (table.id, f.id, f.kind, f.reaches)
        for table in platform_dictionary().tables
        for f in table.fields
        if f.category is Category.PROFESSIONAL
    ]
    assert professional == [("prescription", "prescripteur_rpps", Kind.RPPS, Reaches.PSEUDONYM)]


def test_no_kind_of_value_is_free_text() -> None:
    # Each is checked by a shape, or against a list the dictionary closes.
    assert set(Kind) - set(SHAPES) == {Kind.CODE, Kind.ANALYSIS, Kind.UNIT}
    assert set(WRITTEN) == set(Kind)
    for kind in ("text", "document", "comment"):
        said = raw()
        field(said, "patient", "nom")["kind"] = kind
        with pytest.raises(ValidationError, match="kind"):
            Dictionary.model_validate(said)
    # Names, the one kind with spaces in it, stay in the nominative zone.
    names = [
        (table.id, f.id, f.reaches)
        for table in platform_dictionary().tables
        for f in table.fields
        if f.kind is Kind.NAME
    ]
    assert names == [("patient", "nom", Reaches.NEVER), ("patient", "prenom", Reaches.NEVER)]


def test_whatever_names_someone_is_replaced_or_stays_behind() -> None:
    for table in platform_dictionary().tables:
        for f in table.fields:
            if f.kind in NAMES_SOMEONE:
                assert f.reaches in (Reaches.NEVER, Reaches.PSEUDONYM), f"{table.id}.{f.id}"
    assert platform_dictionary().by_id["patient"].by_id["date_naissance"].reaches is Reaches.YEAR


def test_an_identity_is_whole_in_the_nominative_zone() -> None:
    identity = [f.id for f in platform_dictionary().identity]
    assert identity == ["nom", "prenom", "date_naissance", "sexe", "ins"]
    # Nothing the warehouse never gets is left out of it.
    never = {f.id for t in platform_dictionary().tables for f in t.fields} - {
        f.id for t in platform_dictionary().tables for f in t.reaching
    }
    assert never == {"nom", "prenom", "ins"} | {"sens", "canal", "date_parole"}
    # What patients say of being there goes to the register of oppositions.
    assert platform_dictionary().by_id[OPPOSITION].reaching == ()


def _set(table: str, name: str, **values: Any) -> Callable[[dict[str, Any]], object]:
    return lambda said: field(said, table, name).update(values)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_set("patient", "patient_id", reaches="as-is"), "names someone"),
        (_set("patient", "ins", reaches="year"), "names someone"),
        (_set("patient", "nom", reaches="pseudonym"), "is a name"),
        (_set("sejour", "patient_id", category="activity"), "names someone"),
        (_set("patient", "sexe", reaches="year"), "only a date has a year"),
        (_set("patient", "sexe", list="inconnue"), "names no list"),
        (_set("patient", "sexe", kind="identifier"), "names its list"),
        (_set("patient", "sexe", planned=True), "only a date may be planned"),
        (_set("acte", "code_ccam", refers="sejour"), "only an identifier refers"),
        (_set("sejour", "patient_id", refers="acte"), "has no key or comes later"),
        (_set("sejour", "patient_id", refers="mesure"), "has no key or comes later"),
        (_set("sejour", "date_debut", required=False), "says when its data was collected"),
        (_set("sejour", "date_fin", after="date_naissance"), "comes after no field"),
        (_set("sejour", "date_fin", after="finess"), "comes after no field"),
        (_set("sejour", "sejour_id", required=False), "the key is a required identifier"),
        (_set("sejour", "patient_id", refers=None), "identifies no row of any table"),
        (_set("sejour", "patient_id", required=False), "a `sejour` names its `patient`"),
        (_set("mesure", "valeur", reaches="never"), "`mesure.valeur` would be lost"),
        (lambda said: said["tables"][2].update(key="sejour_id"), "no other table, have a key"),
        (_set("opposition", "sens", reaches="as-is"), "nothing of `opposition` reaches"),
        (_set("opposition", "canal", required=False), "who opposes, what they say, how and when"),
        (lambda said: said["tables"].pop(), "who opposes, what they say, how and when"),
        (
            lambda said: said["tables"][-1]["fields"].append(
                field(said, "opposition", "canal") | {"id": "motif"}
            ),
            "and no more",
        ),
        (_set("opposition", "sens", list="sexe"), "says `opposition` or `levee`"),
        (_set("administration", "unite", **{"with": "voies"}), "given with no optional field"),
        (_set("biologie", "code_loinc", required=False), "is the unit of no analysis"),
        (_set("biologie", "valeur", comment="?"), "Extra inputs"),
        (lambda said: said["tables"].append(said["tables"][-1]), "declared twice"),
        (lambda said: said["tables"][0]["fields"].append(said["tables"][0]["fields"][0]), "twice"),
        (lambda said: said["lists"].append(said["lists"][0]), "declared twice"),
        (lambda said: said["analyses"].append(said["analyses"][0]), "declared twice"),
        (lambda said: said["analyses"][0].update(code="22664-8"), "check digit"),
        (lambda said: said["analyses"][0].update(table="acte"), "its list of analyses"),
    ],
)
def test_a_dictionary_that_breaks_a_rule_is_refused(
    change: Callable[[dict[str, Any]], object], reason: str
) -> None:
    Dictionary.model_validate(raw())
    said = raw()
    change(said)
    with pytest.raises(ValidationError, match=reason):
        Dictionary.model_validate(said)


def test_the_dictionary_is_shown_whole() -> None:
    dictionary = platform_dictionary()
    shown = render_dictionary(dictionary)
    for table in dictionary.tables:
        assert f"(`{table.id}.csv`)" in shown
        for f in table.fields:
            assert f"| `{f.id}` | {f.label} |" in shown
    for analysis in dictionary.analyses:
        assert f"| {analysis.code} |" in shown
    for left in dictionary.core.left_out:
        assert f"| {left.item} | {left.reason} |" in shown
    assert "© Regenstrief Institute" in shown
    # How to write a deposit is told as it is checked.
    assert f"`format` : `{FORMAT}` ; `version` : `{VERSION}`" in shown
    for said in (MANIFEST, *Manifest.model_fields, *DeclaredTable.model_fields):
        assert f"`{said}`" in shown
    # A table's row has as many cells as its header: no label breaks one.
    width = None
    for line in shown.splitlines():
        if not line.startswith("|"):
            width = None
            continue
        width = width or line.count("|")
        assert line.count("|") == width, line
