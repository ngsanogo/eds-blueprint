"""Made-up deposits: what a source's extraction looks like, with nobody in it.

They serve the tests, the lab and whoever writes an extraction. Nothing
comes from a real record. The situations are inspired by the ten made-up
cases the common core's guide publishes (`dictionary.yaml`), and the values
around them come from a generator seeded by the caller: the same seed makes
the same deposit.

Nobody can be taken for a real person. Surnames are words of the landscape,
INS numbers name a country code that is not given to any, and the numbers of
prescribers and of the establishment begin with a department that does not
exist.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import IO, Any, NamedTuple

import yaml

from eds.intake.deposit import FORMAT, MANIFEST, VERSION, DeclaredTable, Manifest
from eds.intake.dictionary import (
    CHANNEL,
    NO_LONGER,
    OPPOSES,
    OPPOSITION,
    SAID_ON,
    SAYS,
    WHO,
    Dictionary,
)
from eds.intake.values import ins_key, mod10

SOURCES = "sources.yaml"
SOURCE = "dossier-patient"
FINESS = "990000018"
# fmt: off
SURNAMES = (
    "Aubépine", "Bocage", "Clairière", "Coteau", "Digue", "Estuaire", "Falaise", "Garrigue",
    "Hameau", "Jonquille", "Lagune", "Lisière", "Marais", "Névé", "Orée", "Presqu'île", "Ravine",
    "Ruisseau", "Saule", "Sentier", "Tourbière", "Vallon",
)
FIRST_NAMES = {
    "f": ("Ambre", "Capucine", "Églantine", "Flore", "Iris", "Marguerite", "Prune", "Rose"),
    "h": ("Anis", "Basile", "Cyprien", "Florent", "Hyacinthe", "Laurent", "Narcisse", "Romarin"),
    "i": ("Automne", "Brume", "Camille", "Céleste", "Dominique"),
}
# fmt: on
HOME = "8"


class Range(NamedTuple):
    """What a result is drawn between, and the bounds its laboratory gives."""

    low: str
    high: str
    normal: tuple[str, str] | None = None


# Every analysis of the dictionary, as drawn for someone who has nothing special.
USUAL = {
    "22664-7": Range("2.8", "7.6", ("2.5", "7.8")),
    "14682-9": Range("55", "100", ("50", "104")),
    "35591-7": Range("75", "120"),
    "77147-7": Range("70", "110"),
    "62238-1": Range("72", "115"),
    "6690-2": Range("4.2", "9.8", ("4.0", "10.0")),
    "718-7": Range("12.2", "16.4", ("12.0", "17.0")),
    "4544-3": Range("37", "49", ("36", "50")),
    "789-8": Range("4.1", "5.6", ("4.0", "5.7")),
    "30428-7": Range("81", "97", ("80", "98")),
    "777-3": Range("160", "390", ("150", "400")),
    "26499-4": Range("2.0", "6.8", ("1.8", "7.5")),
    "26474-7": Range("1.1", "3.8", ("1.0", "4.0")),
    "26449-9": Range("0.05", "0.45", ("0.00", "0.50")),
    "26484-6": Range("0.25", "0.90", ("0.20", "1.00")),
    "5894-1": Range("75", "100", ("70", "100")),
    "14979-9": Range("26", "37", ("25", "38")),
    "30239-8": Range("12", "38", ("5", "40")),
    "1743-4": Range("9", "40", ("5", "41")),
    "2324-2": Range("10", "52", ("8", "60")),
    "6768-6": Range("42", "118", ("40", "120")),
    "14631-6": Range("5", "19", ("3", "21")),
    "29760-6": Range("1", "4", ("0", "5")),
    "14749-6": Range("4.2", "5.9", ("3.9", "6.1")),
    "4548-4": Range("4.5", "5.8", ("4.0", "6.0")),
    "29463-7": Range("48", "96"),
    "8302-2": Range("152", "189"),
    "8480-6": Range("105", "142"),
    "8462-4": Range("58", "86"),
}
BLOOD_COUNT = ("6690-2", "718-7", "4544-3", "789-8", "30428-7", "777-3", "26499-4", "26474-7")
KIDNEYS = ("22664-7", "14682-9", "62238-1")
LIVER = ("30239-8", "1743-4", "2324-2", "6768-6", "14631-6", "29760-6")
VITALS = ("29463-7", "8302-2", "8480-6", "8462-4")


class Drug(NamedTuple):
    atc: str
    route: str
    dose: str
    unit: str
    days: int = 3


@dataclass(frozen=True)
class Situation:
    """One reason to come: what it is coded as, and what it changes to the usual values."""

    ages: tuple[int, int]
    diagnoses: tuple[tuple[str, str], ...]
    wards: tuple[str, ...]
    nights: tuple[int, int] = (2, 6)
    kind: str = "hospitalisation"
    sexes: str = "hf"
    acts: tuple[str, ...] = ()
    drugs: tuple[Drug, ...] = ()
    analyses: tuple[str, ...] = BLOOD_COUNT + KIDNEYS
    unusual: Mapping[str, Range] | None = None
    # Of a hundred stays, how many end with the patient's death.
    deaths: int = 0


SITUATIONS = (
    Situation(  # a heart attack
        ages=(45, 85),
        diagnoses=(("I219", "DP"), ("E780", "DA"), ("I10", "DA")),
        wards=("URG", "USIC", "CARDIO"),
        acts=("DEQP003",),
        drugs=(
            Drug("B01AC06", "orale", "75", "mg"),
            Drug("B01AC24", "orale", "90", "mg"),
            Drug("B01AB01", "intraveineuse", "5000", "[IU]", 1),
            Drug("C10AA05", "orale", "80", "mg"),
            Drug("C07AB07", "orale", "2.5", "mg"),
        ),
        analyses=BLOOD_COUNT + KIDNEYS + ("14979-9", "4548-4"),
        deaths=6,
    ),
    Situation(  # a bleeding ulcer
        ages=(40, 80),
        diagnoses=(("K254", "DP"), ("D62", "DA")),
        wards=("URG", "GASTRO"),
        acts=("HEQE002",),
        drugs=(Drug("A02BC01", "intraveineuse", "40", "mg"),),
        analyses=BLOOD_COUNT + KIDNEYS + ("5894-1",),
        unusual={
            "718-7": Range("6.9", "9.8", ("12.0", "17.0")),
            "4544-3": Range("21", "30", ("36", "50")),
        },
        deaths=2,
    ),
    Situation(  # a birth
        ages=(20, 42),
        diagnoses=(("O800", "DP"), ("Z370", "DA")),
        wards=("MATER",),
        nights=(3, 4),
        sexes="f",
        acts=("JQGD010",),
        drugs=(Drug("B03BB01", "orale", "5", "mg"),),
        analyses=BLOOD_COUNT,
    ),
    Situation(  # an infection of the lungs
        ages=(25, 90),
        diagnoses=(("J189", "DP"),),
        wards=("URG", "PNEUMO"),
        nights=(3, 9),
        acts=("ZBQK002",),
        drugs=(
            Drug("J01CR02", "intraveineuse", "1", "g", 5),
            Drug("N02BE01", "orale", "1", "g"),
        ),
        unusual={
            "6690-2": Range("11.5", "21.0", ("4.0", "10.0")),
            "26499-4": Range("8.5", "17.5", ("1.8", "7.5")),
        },
        deaths=5,
    ),
    Situation(  # the follow-up of a heart disease
        ages=(50, 88),
        diagnoses=(("I251", "DP"), ("I10", "DA")),
        wards=("CARDIO-CS",),
        nights=(0, 0),
        kind="consultation",
        acts=("DEQP003",),
        analyses=("718-7", "14682-9", "62238-1", "4548-4"),
    ),
    Situation(  # a migraine seen in the emergency room
        ages=(18, 60),
        diagnoses=(("G439", "DP"),),
        wards=("URG",),
        nights=(0, 0),
        kind="urgences",
        drugs=(Drug("N02CC01", "orale", "50", "mg", 1),),
        analyses=BLOOD_COUNT,
    ),
    Situation(  # a broken hip
        ages=(70, 97),
        diagnoses=(("S7210", "DP"), ("M810", "DA")),
        wards=("URG", "ORTHO"),
        nights=(6, 14),
        acts=("NBCA008",),
        drugs=(
            Drug("B01AB05", "sous-cutanee", "4000", "[IU]", 6),
            Drug("N02BE01", "orale", "1", "g", 5),
        ),
        analyses=BLOOD_COUNT + KIDNEYS + ("5894-1", "14979-9"),
        deaths=7,
    ),
    Situation(  # a cirrhosis, its fluid drained in a day
        ages=(45, 75),
        diagnoses=(("K703", "DP"), ("R18", "DA")),
        wards=("GASTRO-HDJ",),
        nights=(0, 0),
        kind="hospitalisation-partielle",
        acts=("HPHB003",),
        drugs=(Drug("B05AA01", "intraveineuse", "20", "g", 1),),
        analyses=BLOOD_COUNT + KIDNEYS + LIVER + ("5894-1",),
        unusual={
            "777-3": Range("55", "130", ("150", "400")),
            "5894-1": Range("38", "66", ("70", "100")),
            "2324-2": Range("90", "420", ("8", "60")),
            "14631-6": Range("28", "85", ("3", "21")),
            "29760-6": Range("12", "40", ("0", "5")),
        },
    ),
    Situation(  # a bronchitis that worsens
        ages=(50, 85),
        diagnoses=(("J441", "DP"), ("Z880", "DA")),
        wards=("URG", "PNEUMO"),
        nights=(4, 10),
        drugs=(
            Drug("R03AL04", "inhalee", "1", "1", 5),
            Drug("H02AB06", "orale", "40", "mg", 5),
        ),
        deaths=4,
    ),
    Situation(  # diabetes, followed up
        ages=(40, 85),
        diagnoses=(("E119", "DP"),),
        wards=("DIABETO-CS",),
        nights=(0, 0),
        kind="consultation",
        drugs=(Drug("A10BA02", "orale", "1", "g", 1),),
        analyses=("14749-6", "4548-4", "14682-9", "62238-1"),
        unusual={
            "14749-6": Range("6.8", "13.5", ("3.9", "6.1")),
            "4548-4": Range("6.4", "10.8", ("4.0", "6.0")),
        },
    ),
)


def _drawn(draw: random.Random, between: Range) -> str:
    """A value between two, with as many decimals as the first is written with."""
    low, high = Decimal(between.low), Decimal(between.high)
    places = -int(low.as_tuple().exponent)
    steps = int((high - low).scaleb(places))
    return str(low + Decimal(draw.randint(0, steps)).scaleb(-places))


def _prescriber(number: int) -> str:
    body = f"99{number:08d}"
    return next(body + str(key) for key in range(10) if mod10(body + str(key)))


class _Writer:
    """One table's file, its rows counted as they are written."""

    def __init__(self, file: IO[str], fields: tuple[str, ...]) -> None:
        self.rows = 0
        self._csv = csv.DictWriter(file, fields, restval="", lineterminator="\n")
        self._csv.writeheader()

    def put(self, **values: str) -> None:
        self._csv.writerow(values)
        self.rows += 1


def _moment(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M")


class _Hospital:
    """Writes patients one after the other, so that a large deposit is not held in memory."""

    def __init__(
        self,
        draw: random.Random,
        tables: dict[str, _Writer],
        units: dict[str, str],
        until: datetime,
    ) -> None:
        self.draw = draw
        self.tables = tables
        self.units = units
        self.until = until
        self.stays = 0

    def patient(self, number: int) -> None:
        draw = self.draw
        situation = draw.choice(SITUATIONS)
        sex = "i" if situation.sexes == "hf" and draw.random() < 0.01 else None
        sex = sex or draw.choice(situation.sexes)
        patient_id = f"IPP{number:07d}"
        begins = [
            self.until - timedelta(days=draw.randint(20, 1000), minutes=draw.randint(0, 1439))
            for _ in range(draw.choice((1, 1, 1, 2, 3)))
        ]
        begins.sort()
        # Stays of one patient do not overlap: the longest one is shorter than the gap.
        begins = [
            b for i, b in enumerate(begins) if i == 0 or b - begins[i - 1] > timedelta(days=20)
        ]
        age = draw.randint(*situation.ages)
        born = (begins[0] - timedelta(days=round(age * 365.25) + draw.randint(0, 364))).date()
        died = None
        for begin in begins:
            died = self._stay(patient_id, situation, begin)
            if died is not None:
                break
        ins = ""
        if sex != "i" and draw.random() < 0.9:
            body = f"{'1' if sex == 'h' else '2'}{born:%y%m}99000{draw.randint(1, 999):03d}"
            ins = body + ins_key(body)
        self.tables["patient"].put(
            patient_id=patient_id,
            nom=draw.choice(SURNAMES),
            prenom=draw.choice(FIRST_NAMES[sex]),
            date_naissance=born.isoformat(),
            sexe=sex,
            ins=ins,
            code_geographique=f"99{draw.randint(0, 99):03d}",
            date_deces=died.date().isoformat() if died else "",
            source_deces="sih" if died else "",
            date_recueil=begins[-1 if died is None else 0].date().isoformat(),
        )

    def oppositions(self) -> None:
        """Two people this deposit says nothing else of: one opposes, the other no longer does."""
        for who, says, channel, days in (
            ("IPP9000001", OPPOSES, "formulaire", 12),
            ("IPP9000002", OPPOSES, "courrier", 200),
            ("IPP9000002", NO_LONGER, "guichet", 30),
        ):
            said_on = (self.until - timedelta(days=days)).date().isoformat()
            self.tables[OPPOSITION].put(
                **{WHO: who, SAYS: says, CHANNEL: channel, SAID_ON: said_on}
            )

    def _stay(self, patient_id: str, situation: Situation, begin: datetime) -> datetime | None:
        """Writes one stay and what was done in it; says when the patient died, if they did."""
        draw = self.draw
        self.stays += 1
        stay = {"sejour_id": f"IEP{self.stays:08d}"}
        person = {"patient_id": patient_id}
        nights = draw.randint(*situation.nights)
        end = begin + timedelta(days=nights, minutes=draw.randint(30, 420))
        dead = draw.randint(1, 100) <= situation.deaths
        self.tables["sejour"].put(
            **stay,
            **person,
            finess=FINESS,
            type_sejour=situation.kind,
            mode_entree=HOME,
            mode_sortie="9" if dead else HOME,
            date_debut=_moment(begin),
            date_fin=_moment(end),
        )
        # The wards share the stay out evenly, one after the other.
        share = (end - begin) / len(situation.wards)
        for place, ward in enumerate(situation.wards):
            self.tables["passage"].put(
                **stay,
                code_unite=ward,
                date_debut=_moment(begin + share * place),
                date_fin=_moment(begin + share * (place + 1)),
            )
        for code, kind in situation.diagnoses:
            self.tables["diagnostic"].put(
                **stay, code_cim10=code, type_diagnostic=kind, date_recueil=end.date().isoformat()
            )
        for code in situation.acts:
            self.tables["acte"].put(
                **stay, code_ccam=code, date_acte=_moment(begin + (end - begin) * draw.random())
            )
        unusual = situation.unusual or {}
        for day in range(0, nights + 1, 2):
            at = min(begin + timedelta(days=day, minutes=draw.randint(5, 25)), end)
            for code in situation.analyses:
                between = unusual.get(code, USUAL[code])
                bounds = between.normal or ("", "")
                self.tables["biologie"].put(
                    **person,
                    **stay,
                    code_loinc=code,
                    valeur=_drawn(draw, between),
                    unite=self.units[code],
                    borne_inf=bounds[0],
                    borne_sup=bounds[1],
                    date_prelevement=_moment(at),
                )
        for code in VITALS:
            self.tables["mesure"].put(
                **person,
                **stay,
                code_loinc=code,
                valeur=_drawn(draw, USUAL[code]),
                unite=self.units[code],
                date_mesure=_moment(min(begin + timedelta(minutes=10), end)),
            )
        for drug in situation.drugs:
            self._drug(person | stay, drug, begin, end)
        return end if dead else None

    def _drug(self, whose: dict[str, str], drug: Drug, begin: datetime, end: datetime) -> None:
        last = begin + timedelta(days=drug.days - 1)
        what = {"code_atc": drug.atc, "voie": drug.route}
        self.tables["prescription"].put(
            **whose,
            **what,
            prescripteur_rpps=_prescriber(self.draw.randint(1, 40)),
            date_prescription=begin.date().isoformat(),
            date_debut=begin.date().isoformat(),
            date_fin=last.date().isoformat(),
        )
        for day in range(drug.days):
            at = begin + timedelta(days=day, minutes=45)
            if at <= end:
                self.tables["administration"].put(
                    **whose, **what, quantite=drug.dose, unite=drug.unit, date_debut=_moment(at)
                )


def example_catalogue(dictionary: Dictionary) -> dict[str, Any]:
    """A catalogue of sources that declares the made-up one."""
    return {
        "sources": [
            {
                "id": SOURCE,
                "label": "Dossier patient informatisé (exemple fictif)",
                "nature": "care-record",
                "justification": "Données inventées, pour essayer le format de dépôt.",
                "numbering": "hopital-exemple",
                "tables": [table.id for table in dictionary.tables],
            }
        ]
    }


def seal(
    folder: Path, source: str, deposit: str, extracted_at: datetime, rows: Mapping[str, int]
) -> None:
    """Writes the manifest of the tables a folder holds."""
    tables = {}
    for table, count in rows.items():
        with (folder / f"{table}.csv").open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        tables[table] = DeclaredTable(rows=count, sha256=digest)
    manifest = Manifest(
        format=FORMAT,
        version=VERSION,
        source=source,
        deposit=deposit,
        extracted_at=extracted_at,
        tables=tables,
    )
    text = json.dumps(manifest.model_dump(mode="json"), indent=2)
    (folder / MANIFEST).write_text(text + "\n", encoding="utf-8")


def write_example(
    out: Path,
    dictionary: Dictionary,
    *,
    patients: int,
    seed: int,
    extracted_at: datetime,
    number: int = 1,
) -> Path:
    """Writes a catalogue of sources and one deposit under `out`; returns the deposit's folder."""
    deposit = f"{extracted_at:%Y%m%d}-{number}"
    folder = out / deposit
    out.mkdir(parents=True, exist_ok=True)
    # Never over a catalogue already there: it could be a site's own.
    with (out / SOURCES).open("x", encoding="utf-8") as declared:
        yaml.safe_dump(example_catalogue(dictionary), declared, allow_unicode=True, sort_keys=False)
    folder.mkdir()
    files: dict[str, IO[str]] = {}
    try:
        tables = {}
        for table in dictionary.tables:
            files[table.id] = (folder / f"{table.id}.csv").open("w", encoding="utf-8", newline="")
            tables[table.id] = _Writer(files[table.id], tuple(table.by_id))
        hospital = _Hospital(
            random.Random(seed),  # noqa: S311 - made-up data, not a secret
            tables,
            {analysis.code: analysis.units[0] for analysis in dictionary.analyses},
            datetime.combine(extracted_at.date(), time()),
        )
        for number in range(1, patients + 1):
            hospital.patient(number)
        hospital.oppositions()
    finally:
        for file in files.values():
            file.close()
    rows = {table: writer.rows for table, writer in tables.items()}
    seal(folder, SOURCE, deposit, extracted_at, rows)
    return folder
