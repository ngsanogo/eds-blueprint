"""A made-up vocabulary: a few concepts, as a site's own would hold them.

Their numbers are of the range OMOP leaves to each site, so that a number the
product would have written by itself could not be taken for one of these.

Run as a program, it writes them as an archive of OHDSI's site Athena, for the
lab to load:

    uv run python -m tests.warehouse.vocabulary DIRECTORY
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from psycopg import Connection

FIRST = 2_000_000_000

# Domain, vocabulary, code, name, whether it is a standard concept.
type Concept = tuple[str, str, str, str, str | None]
CONCEPTS: list[Concept] = [
    ("Metadata", "None", "No matching concept", "No matching concept", None),
    ("Gender", "Gender", "M", "MALE", "S"),
    ("Gender", "Gender", "F", "FEMALE", "S"),
    ("Visit", "Visit", "IP", "Inpatient Visit", "S"),
    ("Visit", "Visit", "OP", "Outpatient Visit", "S"),
    ("Visit", "Visit", "ER", "Emergency Room Visit", "S"),
    ("Meas Value Operator", "SNOMED", "o1", "<", "S"),
    ("Meas Value Operator", "SNOMED", "o2", "<=", "S"),
    ("Meas Value Operator", "SNOMED", "o3", ">=", "S"),
    ("Meas Value Operator", "SNOMED", "o4", ">", "S"),
    *(
        ("Type Concept", "Type Concept", f"t{number}", name, "S")
        for number, name in enumerate(
            [
                "EHR",
                "EHR encounter record",
                "EHR billing record",
                "EHR physical examination",
                "EHR prescription",
                "EHR administration record",
                "Lab",
                "Government report",
                "Death Certificate",
                "Standard algorithm from EHR",
            ]
        )
    ),
    ("Unit", "UCUM", "kg", "kilogram", "S"),
    ("Unit", "UCUM", "g/dL", "gram per deciliter", "S"),
    ("Unit", "UCUM", "umol/L", "micromole per liter", "S"),
    ("Measurement", "LOINC", "29463-7", "Body weight", "S"),
    ("Measurement", "LOINC", "718-7", "Hemoglobin", "S"),
    ("Measurement", "LOINC", "14682-9", "Creatinine", "S"),
    ("Route", "SNOMED", "r1", "Oral", "S"),
]


def write_vocabulary(owner: Connection) -> None:
    for number, (domain, vocabulary, code, name, standard) in enumerate(CONCEPTS):
        add_concept(
            owner,
            domain,
            vocabulary,
            code,
            name=name,
            standard=standard is not None,
            number=FIRST + number if number else 0,
        )


def add_concept(
    owner: Connection,
    domain: str,
    vocabulary: str,
    code: str,
    *,
    name: str = "made up",
    standard: bool = True,
    invalid: str | None = None,
    number: int | None = None,
) -> int:
    """Adds a concept and returns its number."""
    row = owner.execute(
        "insert into omop.concept (concept_id, concept_name, domain_id, vocabulary_id, "
        "concept_class_id, standard_concept, concept_code, valid_start_date, valid_end_date, "
        "invalid_reason) select coalesce(%s, max(concept_id) + 1, 0), %s, %s, %s, 'made up', %s, "
        "%s, '1970-01-01', '2099-12-31', %s from omop.concept returning concept_id",
        [number, name, domain, vocabulary, "S" if standard else None, code, invalid],
    ).fetchone()
    assert row is not None
    return int(row[0])


def maps_to(owner: Connection, source: int, standard: int, *, invalid: str | None = None) -> None:
    owner.execute(
        "insert into omop.concept_relationship (concept_id_1, concept_id_2, relationship_id, "
        "valid_start_date, valid_end_date, invalid_reason) "
        "values (%s, %s, 'Maps to', '1970-01-01', '2099-12-31', %s)",
        [source, standard, invalid],
    )


def site_says(owner: Connection, kind: str, value: str, concept: int) -> None:
    """What the site adds to the vocabulary, in OMOP's own table for it."""
    owner.execute(
        "insert into omop.source_to_concept_map (source_code, source_concept_id, "
        "source_vocabulary_id, target_concept_id, target_vocabulary_id, valid_start_date, "
        "valid_end_date) values (%s, 0, %s, %s, 'made up', '1970-01-01', '2099-12-31')",
        [value, kind, concept],
    )


def concept_named(owner: Connection, name: str) -> int:
    row = owner.execute(
        "select concept_id from omop.concept where concept_name = %s", [name]
    ).fetchone()
    assert row is not None
    return int(row[0])


# The columns of each file, as Athena writes them.
FILES = {
    "CONCEPT": "concept_id concept_name domain_id vocabulary_id concept_class_id "
    "standard_concept concept_code valid_start_date valid_end_date invalid_reason",
    "CONCEPT_ANCESTOR": "ancestor_concept_id descendant_concept_id min_levels_of_separation "
    "max_levels_of_separation",
    "CONCEPT_CLASS": "concept_class_id concept_class_name concept_class_concept_id",
    "CONCEPT_RELATIONSHIP": "concept_id_1 concept_id_2 relationship_id valid_start_date "
    "valid_end_date invalid_reason",
    "CONCEPT_SYNONYM": "concept_id concept_synonym_name language_concept_id",
    "DOMAIN": "domain_id domain_name domain_concept_id",
    "DRUG_STRENGTH": "drug_concept_id ingredient_concept_id amount_value amount_unit_concept_id "
    "numerator_value numerator_unit_concept_id denominator_value denominator_unit_concept_id "
    "box_size valid_start_date valid_end_date invalid_reason",
    "RELATIONSHIP": "relationship_id relationship_name is_hierarchical defines_ancestry "
    "reverse_relationship_id relationship_concept_id",
    "VOCABULARY": "vocabulary_id vocabulary_name vocabulary_reference vocabulary_version "
    "vocabulary_concept_id",
}
EVER = ("19700101", "20991231", "")
VERSION = "v5.0 31-AUG-26"
type Rows = dict[str, list[tuple[object, ...]]]


def athena(version: str = VERSION, concepts: list[Concept] | None = None) -> Rows:
    """The rows of an archive that holds the concepts above and some more.

    Those added are (domain, vocabulary, code, name, "S" or nothing), and
    numbered after the others.
    """
    held = [*CONCEPTS, *(concepts or [])]
    vocabularies = sorted({vocabulary for _, vocabulary, _, _, _ in held})
    return {
        **{name: [] for name in FILES},
        "CONCEPT": [
            (
                FIRST + number if number else 0,
                *(name, domain, vocabulary, "made up", standard or "", code, *EVER),
            )
            for number, (domain, vocabulary, code, name, standard) in enumerate(held)
        ],
        "DOMAIN": [(domain, domain, 0) for domain in sorted({domain for domain, *_ in held})],
        "VOCABULARY": [
            (name, name, "made up", version if name == "None" else "", 0) for name in vocabularies
        ],
    }


def write_archive(into: Path, rows: Rows) -> Path:
    """Writes them as Athena does: tabs between fields, a first line that names them."""
    with zipfile.ZipFile(into, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, columns in FILES.items():
            lines = [columns.split(), *rows[name]]
            text = "".join("\t".join(map(str, line)) + "\n" for line in lines)
            archive.writestr(f"{name}.csv", text)
    return into


# A code of the made-up deposits that the vocabulary above lacks, for the lab's
# site to map: a treatment by mouth.
LAB_MAP = """source_vocabulary_id,source_code,target_concept_id,source_code_description
eds:voie,orale,{oral},Voie orale
"""


def main() -> None:
    into = Path(sys.argv[1])
    rows = athena()
    write_archive(into / "athena.zip", rows)
    (oral,) = [row[0] for row in rows["CONCEPT"] if row[1] == "Oral"]
    (into / "map.csv").write_text(LAB_MAP.format(oral=oral), encoding="utf-8")


if __name__ == "__main__":
    main()
