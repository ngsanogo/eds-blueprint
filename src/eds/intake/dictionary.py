"""The data dictionary: the closed list of what a deposit may hold.

The rules below hold whatever the list becomes. A field belongs to one
category the référentiel authorises, and the categories are written here, not
in the list: there is none for a document, a genetic result or a location
trace, so the list cannot take one. There is no kind of value for free text.
A patient's identity reaches the warehouse only reduced (a coded sex, a year
of birth), and an identifier only as a pseudonym.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from functools import cache, cached_property
from importlib import resources
from typing import Annotated, NamedTuple, Self

import yaml
from pydantic import Field, HttpUrl, StringConstraints, model_validator

from eds.compliance.model import Model, Slug, Text
from eds.intake.values import WRITTEN, Kind, mod10

# The two tables whose rows have an identifier of their own.
PATIENT, STAY = "patient", "sejour"
# The one that goes to the register of oppositions, and its fields: who, what
# they say, how and when they said it.
OPPOSITION = "opposition"
WHO, SAYS, CHANNEL, SAID_ON = "patient_id", "sens", "canal", "date_parole"
# What they say, as its list names it: no other word is understood.
OPPOSES, NO_LONGER = "opposition", "levee"

FieldId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")]
LoincCode = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,5}-[0-9]$")]


class Category(StrEnum):
    """The categories of the référentiel a field may belong to, and no others."""

    IDENTITY = "identity"
    MEASUREMENTS = "measurements"
    LABORATORY = "laboratory"
    PRESCRIPTIONS = "prescriptions"
    ACTIVITY = "activity"
    VITAL_STATUS = "vital-status"
    PROFESSIONAL = "professional"


# Where the référentiel authorises what is about a patient: who they are, and their health.
_IDENTITY = "5.2.1.1"  # NOSONAR - a section's number, and no address
_HEALTH = "5.2.1.2"  # NOSONAR - a section's number, and no address


class Authorised(NamedTuple):
    # Where the référentiel authorises it.
    point: str
    label: str


CATEGORIES = {
    Category.IDENTITY: Authorised(
        _IDENTITY, "Données directement identifiantes et administratives du patient"
    ),
    Category.MEASUREMENTS: Authorised(_HEALTH, "Poids, taille et observations paramédicales"),
    Category.LABORATORY: Authorised(_HEALTH, "Résultats d'analyses de biologie"),
    Category.PRESCRIPTIONS: Authorised(_HEALTH, "Prescriptions et administrations de médicaments"),
    Category.ACTIVITY: Authorised(_HEALTH, "Données médico-administratives du PMSI local"),
    Category.VITAL_STATUS: Authorised(_HEALTH, "Statut vital"),
    Category.PROFESSIONAL: Authorised("5.2.2", "Identification d'un professionnel de santé"),
}


class Reaches(StrEnum):
    """What the warehouse gets of a field."""

    NEVER = "never"
    PSEUDONYM = "pseudonym"
    YEAR = "year"
    AS_IS = "as-is"


REACHES_LABELS = {
    Reaches.NEVER: "jamais",
    Reaches.PSEUDONYM: "un pseudonyme",
    Reaches.YEAR: "l'année seule",
    Reaches.AS_IS: "la valeur",
}

# Values that name someone: the warehouse gets a pseudonym of them, or nothing.
NAMES_SOMEONE = frozenset({Kind.IDENTIFIER, Kind.NAME, Kind.INS, Kind.RPPS})
# Kinds whose values follow one another, so that a field may come after another.
ORDERED = frozenset({Kind.DATE, Kind.MOMENT, Kind.NUMBER})
WHEN = frozenset({Kind.DATE, Kind.MOMENT})


class LeftOut(Model):
    """An item of the common core this version does not take."""

    item: Text
    reason: Text


class Guide(Model):
    title: Text
    version: Text
    url: HttpUrl
    holds: Text


class Core(Model):
    """The common core the dictionary is drawn from, and the guides that publish it."""

    publisher: Text
    licence: Text
    consulted_on: date
    guides: tuple[Guide, ...] = Field(min_length=1)
    left_out: tuple[LeftOut, ...]


class ValueList(Model):
    id: Slug
    label: Text
    values: dict[Text, Text] = Field(min_length=1)


class DataField(Model):
    id: FieldId
    label: Text
    kind: Kind
    required: bool
    category: Category
    reaches: Reaches
    list: Slug | None = None
    refers: Slug | None = None
    after: FieldId | None = None
    given_with: FieldId | None = Field(default=None, alias="with")
    planned: bool = False

    @model_validator(mode="after")
    def _keeps_identities_apart(self) -> Self:
        if (self.kind is Kind.CODE) != (self.list is not None):
            raise ValueError(f"`{self.id}`: a `code`, and nothing else, names its list")
        if self.refers is not None and self.kind is not Kind.IDENTIFIER:
            raise ValueError(f"`{self.id}`: only an identifier refers to another table")
        if self.planned and self.kind not in WHEN:
            raise ValueError(f"`{self.id}`: only a date may be planned")
        if self.kind in NAMES_SOMEONE and self.reaches not in (Reaches.NEVER, Reaches.PSEUDONYM):
            raise ValueError(
                f"`{self.id}` names someone: the warehouse gets a pseudonym of it, or nothing"
            )
        if self.kind is Kind.NAME and self.reaches is not Reaches.NEVER:
            raise ValueError(f"`{self.id}` is a name: no pseudonym is given to a name")
        if self.kind in NAMES_SOMEONE and self.category not in (
            Category.IDENTITY,
            Category.PROFESSIONAL,
        ):
            raise ValueError(f"`{self.id}` names someone: its category is one of identities")
        if self.reaches is Reaches.YEAR and self.kind not in WHEN:
            raise ValueError(f"`{self.id}`: only a date has a year")
        return self


class Table(Model):
    id: Slug
    label: Text
    about: Text
    key: FieldId | None = None
    collected: FieldId
    fields: tuple[DataField, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _is_coherent(self) -> Self:
        held = {field.id: field for field in self.fields}
        if len(held) != len(self.fields):
            raise ValueError(f"`{self.id}`: a field is declared twice")
        if self.key is not None:
            key = held.get(self.key)
            if key is None or key.kind is not Kind.IDENTIFIER or not key.required:
                raise ValueError(f"`{self.id}`: the key is a required identifier of the table")
        collected = held.get(self.collected)
        if collected is None or collected.kind not in WHEN or not collected.required:
            raise ValueError(
                f"`{self.id}`: every row says when its data was collected, in a required date"
            )
        analysed = any(f.kind is Kind.ANALYSIS and f.required for f in self.fields)
        for field in self.fields:
            if (
                field.kind is Kind.IDENTIFIER
                and field.refers is None
                and field.id != self.key
                # Whoever opposes may be nobody the deposit speaks of.
                and self.id != OPPOSITION
            ):
                raise ValueError(f"`{self.id}.{field.id}` identifies no row of any table")
            if field.kind is Kind.UNIT and not analysed:
                raise ValueError(f"`{self.id}.{field.id}` is the unit of no analysis")
            if field.given_with is not None and (
                field.given_with not in held or field.required or held[field.given_with].required
            ):
                raise ValueError(f"`{self.id}.{field.id}` is given with no optional field")
            if field.after is None:
                continue
            first = held.get(field.after)
            if first is None or first.kind is not field.kind or field.kind not in ORDERED:
                raise ValueError(f"`{self.id}.{field.id}` comes after no field of its kind")
        return self

    @cached_property
    def by_id(self) -> dict[str, DataField]:
        return {field.id: field for field in self.fields}

    @cached_property
    def reaching(self) -> tuple[DataField, ...]:
        """The fields the warehouse gets something of, in the table's order."""
        return tuple(field for field in self.fields if field.reaches is not Reaches.NEVER)


class Analysis(Model):
    """A test or a measure a deposit may hold values of."""

    table: Slug
    code: LoincCode
    label: Text
    group: Text
    units: tuple[Text, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _code_is_one(self) -> Self:
        if not mod10(self.code.replace("-", "")):
            raise ValueError(f"{self.code} is not a LOINC code: its check digit is wrong")
        return self


class Dictionary(Model):
    core: Core
    lists: tuple[ValueList, ...]
    tables: tuple[Table, ...] = Field(min_length=1)
    analyses: tuple[Analysis, ...]

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        lists = {item.id for item in self.lists}
        if len(lists) != len(self.lists):
            raise ValueError("a list of values is declared twice")
        seen: dict[str, Table] = {}
        for table in self.tables:
            if table.id in seen:
                raise ValueError(f"table `{table.id}` is declared twice")
            for field in table.fields:
                if field.list is not None and field.list not in lists:
                    raise ValueError(f"`{table.id}.{field.id}` names no list: `{field.list}`")
                if field.refers is None:
                    continue
                # Tables are checked in their order: a table refers to one already read.
                if field.refers not in seen or seen[field.refers].key is None:
                    raise ValueError(
                        f"`{table.id}.{field.id}` refers to `{field.refers}`, "
                        "which has no key or comes later"
                    )
            seen[table.id] = table
        with_analyses = {
            table.id for table in self.tables if any(f.kind is Kind.ANALYSIS for f in table.fields)
        }
        # The correspondence knows people and their stays, and nothing else (`eds.nominative`).
        if {table.id for table in self.tables if table.key is not None} != {PATIENT, STAY}:
            raise ValueError(f"`{PATIENT}` and `{STAY}`, and no other table, have a key")
        if not any(field.refers == PATIENT and field.required for field in seen[STAY].fields):
            raise ValueError(f"a `{STAY}` names its `{PATIENT}`")
        lost = [
            f"`{table.id}.{field.id}`"
            for table in self.tables
            for field in table.fields
            if field.reaches is Reaches.NEVER and table.id not in (PATIENT, OPPOSITION)
        ]
        if lost:
            raise ValueError(
                f"{', '.join(lost)} would be lost: what the warehouse never gets is part of a "
                f"patient's identity (`{PATIENT}`)"
            )
        said = seen.get(OPPOSITION)
        if (
            said is None
            or set(said.by_id) != {WHO, SAYS, CHANNEL, SAID_ON}
            or said.by_id[WHO].kind is not Kind.IDENTIFIER
            or said.collected != SAID_ON
            or not all(field.required for field in said.fields)
        ):
            raise ValueError(
                f"`{OPPOSITION}` says who opposes, what they say, how and when, and no more"
            )
        if set(self.values.get(str(said.by_id[SAYS].list), ())) != {OPPOSES, NO_LONGER}:
            raise ValueError(f"`{OPPOSITION}.{SAYS}` says `{OPPOSES}` or `{NO_LONGER}`")
        if said.reaching:
            raise ValueError(f"nothing of `{OPPOSITION}` reaches the warehouse")
        if {analysis.table for analysis in self.analyses} != with_analyses:
            raise ValueError("every table of results, and no other, has its list of analyses")
        codes = [(analysis.table, analysis.code) for analysis in self.analyses]
        if len(codes) != len(set(codes)):
            raise ValueError("an analysis is declared twice")
        return self

    @cached_property
    def by_id(self) -> dict[str, Table]:
        return {table.id: table for table in self.tables}

    @cached_property
    def reaching(self) -> tuple[Table, ...]:
        """The tables the warehouse gets something of."""
        return tuple(table for table in self.tables if table.reaching)

    @cached_property
    def identity(self) -> tuple[DataField, ...]:
        """What says who a patient is, which the nominative zone keeps whole."""
        patient = self.by_id[PATIENT]
        return tuple(
            field
            for field in patient.fields
            if field.reaches is Reaches.NEVER
            or (
                field.category is Category.IDENTITY
                and field.kind is not Kind.IDENTIFIER
                and field.id != patient.collected
            )
        )

    @cached_property
    def values(self) -> dict[str, dict[str, str]]:
        return {item.id: item.values for item in self.lists}

    def units(self, table: str) -> dict[str, frozenset[str]]:
        """The units of each analysis a table may hold, by its code."""
        return {
            analysis.code: frozenset(analysis.units)
            for analysis in self.analyses
            if analysis.table == table
        }


def parse_dictionary(text: str) -> Dictionary:
    return Dictionary.model_validate(yaml.safe_load(text))


@cache
def platform_dictionary() -> Dictionary:
    """The dictionary the platform ships with."""
    source = resources.files("eds.intake").joinpath("dictionary.yaml")
    return parse_dictionary(source.read_text(encoding="utf-8"))


# What LOINC's licence asks of a work that quotes its codes.
LOINC_NOTICE = (
    "Les codes d'analyses viennent de LOINC (https://loinc.org), © Regenstrief Institute, Inc. et "
    "le comité LOINC, disponible sans frais aux conditions de https://loinc.org/license. LOINC® "
    "est une marque déposée de Regenstrief Institute, Inc. Les libellés sont ceux du projet."
)


# What an extraction writes, whatever its tables; `deposit.py` checks it.
DEPOSIT = """\
## Écrire un dépôt

Un dépôt est un dossier, sans sous-dossier, qui contient :

- un fichier CSV par table que le catalogue des sources donne à la source, même vide de lignes : \
en UTF-8, les valeurs séparées par des virgules, les noms des champs sur la première ligne, dans \
l'ordre voulu. Une valeur absente est laissée vide ; une valeur qui contient une virgule est mise \
entre guillemets droits ;
- `manifest.json`, qui annonce ce dépôt :
  - `format` : `eds-blueprint-deposit` ; `version` : `1` ;
  - `source` : l'identifiant de la source au catalogue ;
  - `deposit` : le jour de l'extraction et son numéro ce jour-là, par exemple `20261212-1` ;
  - `extracted_at` : le moment de l'extraction, avec son décalage horaire, par exemple \
`2026-12-12T02:00:00+01:00` ;
  - `tables` : pour chaque table, `rows`, son nombre de lignes sans la première, et `sha256`, \
l'empreinte SHA-256 de son fichier.

Une ligne ne renvoie qu'à des lignes du même dépôt : un séjour y est avec son patient.
`eds intake example` écrit un dépôt fictif à prendre pour modèle ; `eds intake check` dit ce qu'il \
faut corriger.

## Déposer

Chaque source dépose en SFTP, avec la clé que l'établissement a déclarée pour elle, sur le serveur \
de la zone d'alimentation. Elle y voit deux dossiers :

- `incoming`, où elle écrit : un dossier par dépôt, qui porte le nom du dépôt (`20261212-1`), et \
`manifest.json` en dernier. Une minute après son dernier changement, le dépôt est pris : il \
disparaît de ce dossier ;
- `reports`, où elle lit la réponse : `20261212-1.md`, pour l'équipe de la source, et \
`20261212-1.json`, pour ses programmes. `loaded_at` y donne l'heure du chargement, et `refusals` \
les motifs d'un refus. Aucune valeur du dépôt n'y est citée.

Les dépôts d'une source sont chargés dans l'ordre de leurs noms ; un dépôt plus ancien que le \
dernier chargé est refusé. Rien ne reste une journée dans ces dossiers : un dépôt resté sans \
manifeste, ou que la plateforme n'a pas pu charger, est supprimé, et le compte rendu le dit."""


def _written(field: DataField, values: dict[str, dict[str, str]]) -> str:
    if field.list is not None:
        return "un code de la liste : " + ", ".join(f"`{code}`" for code in values[field.list])
    return WRITTEN[field.kind]


def render_dictionary(dictionary: Dictionary) -> str:
    """The dictionary as Markdown, for the establishment's teams and the dossier."""
    core = dictionary.core
    lines = [
        "# Dictionnaire des données",
        "",
        "Un dépôt ne contient que les champs ci-dessous : un champ, une table ou un fichier de "
        "plus le fait refuser en entier. Aucun champ ne reçoit de texte libre, de document, de "
        "résultat génétique ni de position géographique.",
        "",
        "La colonne « Dans l'entrepôt » dit ce qui y est écrit de chaque champ.",
        "",
        "Les tables, leurs champs et les analyses sont tirés du socle commun des entrepôts "
        f"hospitaliers, tel que le publient ces guides ({core.publisher}, licence {core.licence}, "
        f"consultés le {core.consulted_on:%d/%m/%Y}). Le projet les a adaptés, et en est seul "
        "responsable : voir « Ce que le socle contient et que le format ne reprend pas ».",
        "",
        *(f"- {g.title} ({g.version}, {g.url}) : {g.holds}." for g in core.guides),
        "",
        DEPOSIT,
    ]
    for table in dictionary.tables:
        collected = table.by_id[table.collected].label
        lines += [
            "",
            f"## {table.label} (`{table.id}.csv`)",
            "",
            table.about,
            f"Date de collecte : « {collected} » (`{table.collected}`).",
            "",
            "| Champ | Donnée | Écriture | Obligatoire | Catégorie | Dans l'entrepôt |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for field in table.fields:
            point, label = CATEGORIES[field.category]
            lines.append(
                f"| `{field.id}` | {field.label} | {_written(field, dictionary.values)} "
                f"| {'oui' if field.required else 'non'} | {label} ({point}) "
                f"| {REACHES_LABELS[field.reaches]} |"
            )
    lines += ["", "## Listes de valeurs"]
    for item in dictionary.lists:
        lines += ["", f"### {item.label}", "", "| Code | Sens |", "| --- | --- |"]
        lines += [f"| `{code}` | {sense} |" for code, sense in item.values.items()]
    lines += [
        "",
        "## Analyses et mesures",
        "",
        "| Table | Groupe | Analyse | Code LOINC | Unités UCUM |",
        "| --- | --- | --- | --- | --- |",
    ]
    for analysis in dictionary.analyses:
        units = ", ".join(f"`{unit}`" for unit in analysis.units)
        lines.append(
            f"| `{analysis.table}` | {analysis.group} | {analysis.label} | {analysis.code} "
            f"| {units} |"
        )
    professionals = [
        (table, field)
        for table in dictionary.tables
        for field in table.fields
        if field.category is Category.PROFESSIONAL
    ]
    lines += [
        "",
        "## Données relatives aux professionnels",
        "",
        "| Champ | Donnée | Dans l'entrepôt |",
        "| --- | --- | --- |",
        *(
            f"| `{table.id}.{field.id}` | {field.label} | {REACHES_LABELS[field.reaches]} |"
            for table, field in professionals
        ),
        "",
        "## Ce que le socle contient et que le format ne reprend pas",
        "",
        "| Donnée du socle | Raison |",
        "| --- | --- |",
        *(f"| {left.item} | {left.reason} |" for left in core.left_out),
        "",
        LOINC_NOTICE,
        "",
    ]
    return "\n".join(lines)
