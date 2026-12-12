"""A made-up vocabulary: a few concepts, as a site's own would hold them.

Their numbers are of the range OMOP leaves to each site, so that a number the
product would have written by itself could not be taken for one of these.
"""

from __future__ import annotations

from psycopg import Connection

FIRST = 2_000_000_000

# Domain, vocabulary, code, name, whether it is a standard concept.
CONCEPTS = [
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
