# 20. Deposits follow the national common core, and their dictionary is closed

Status: accepted; carries out the intake's part of [ADR 5](0005-structured-data-only.md)

## Context

The référentiel lists the categories of data a warehouse may hold (5.2.1.1, 5.2.1.2, 5.2.2), and asks that each source be justified (5.1), that data from research be no older than its protocol allows (8.3.2), and that retention count from the day the data was collected (7.1, 7.2). An establishment has many systems, each with its own words. Someone must decide what a source may send, how it is written, and what happens to the rest.

France has a common core for this. A working group started in January 2023, « Standards et Interopérabilité », chose a first list of data for hospital warehouses: identity, PMSI, laboratory, drugs, measurements. Assistance publique – Hôpitaux de Paris publishes its formalisation in two FHIR implementation guides, both drafts at version 0.1.0 when this record was written: [« Données socles des Entrepôts de Données de Santé Hospitalier »](https://aphp.github.io/IG-FHIR-EDSH-SOCLE-COMMUN) holds the list, the LOINC codes and UCUM units of the analyses, and ten made-up clinical cases; [« Data Management with FHIR »](https://aphp.github.io/IG-fhir-dm) holds a relational model of the same data. The licence file of each names HL7's FHIR licence, Creative Commons CC0.

## Decision

**The dictionary is drawn from the common core.** Its tables, the names of its fields, its analyses and their units come from these guides; [`dictionary.yaml`](../../src/eds/intake/dictionary.yaml) names them, their licence and the day they were read. The project alone answers for what it made of them: their publisher has neither reviewed nor approved it. An establishment that already produces the core has few columns to change. The format is not the guides' FHIR profiles: a hospital's teams extract tables, and a table is what an auditor can read. Note, 2026-12-12: one more table, `opposition`, is the project's own, and nothing of it reaches the warehouse ([ADR 26](0026-oppositions.md)).

**It is adapted to what this version may hold.** Each item left out is named in the dictionary with its reason, and shown with it:

- no label of a diagnosis, an act, an analysis or a drug, and no dosage: each is free text, or a structure the guide announces as unfinished;
- no latitude, longitude or census block of a person's home ([ADR 5](0005-structured-data-only.md)); the PMSI's geographic code, which groups small communes, is the only place there is;
- of professionals, the prescriber's RPPS number alone;
- no tobacco, alcohol or activity: the guide's second part is not finished.

**It is closed, by rules the list cannot change.** The program, not the list, holds the categories of the référentiel, and each field names one; there is none for a document, a genetic result or a location trace. A value is of one of a closed list of kinds, each written one way (a code, a number, a date, an identifier whose key is checked); there is none for free text. Analyses are a list too, because LOINC also codes genetic tests. Each field says what will reach the warehouse of it: nothing, a pseudonym, a year, or the value; a field that names someone can only say nothing or a pseudonym.

**A deposit is a folder**: `manifest.json` (source, number, moment of extraction, and each table's rows and SHA-256), and one CSV file per table its source declares, in UTF-8, the columns named in the first line. It holds all a stay or a patient needs to be understood: a row may refer only to rows of the same deposit.

**What is wrong with its shape refuses it whole; what is wrong with a row sets the row aside.** A source the site did not declare, a research past its date, a file or a column of more, a file altered on its way, an identifier given twice: nothing is taken. A row with a wrong value is set aside with every row that refers to it, and the deposit is refused once a table has more such rows than its source is allowed: none unless the site says otherwise, 5 % at most. A row collected more than twenty years ago is left out, and is nobody's fault.

**A site declares its sources** in one file: what each is (a record of care, or a past research with its protocol and the day its data may be kept until), why the warehouse needs it, and the tables it sends. The steering committee validates that file, and the dossier attaches it.

**A report never quotes a deposit.** It gives tables, fields, rules, counts and the numbers of the first lines concerned. A column or a file of more is counted or numbered, not named: any of them may be a patient's name.

## Consequences

- `eds intake check` tells the team that writes an extraction what to correct, before anything is deployed. `eds intake example` writes a made-up deposit to start from; the tests use the same.
- Seven points are partly delivered, and 7.1 for its collection date: the check exists, and nothing loads a warehouse yet. Each names the proof still to write, that the warehouse takes only what the check accepted; until then the points marked not applicable by design stay "À établir" ([ADR 18](0018-delivered-state-and-evidence-target.md)). Note, 2026-12-12: that proof is written with the loading ([ADR 22](0022-warehouse.md)); what is left to prove is who may load on a site. Note, 2026-12-12: proven on a site too, with the service that does it ([ADR 24](0024-intake-service.md)).
- What the warehouse is meant to get of an identity is a coded sex, a year of birth and, under vital status, a day of death. Those choices are the project's proposal: they are shown in the dictionary for the establishment's data-protection officer to settle.
- A new field, analysis or unit is a change of the dictionary, reviewed as code is, and a new version of the product.
- The check holds in memory the identifiers of patients and stays, and reads the rows one by one: 100,000 made-up patients, seven million rows, took 37 seconds and 80 MB on a laptop.
- The deposit must be out of its sender's reach before it is checked, since its rows are read again when they are loaded. The transit folder that ensures it comes with the loading (SEC-ALI-1).
