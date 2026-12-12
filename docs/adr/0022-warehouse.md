# 22. The warehouse keeps what was deposited, and works OMOP out of it

Status: accepted; carries out the warehouse's part of [ADR 2](0002-seven-zones.md)

## Context

[ADR 2](0002-seven-zones.md) gives the warehouse the OMOP Common Data Model 5.4: researchers know it, and tools, studies and other hospitals speak it. [ADR 21](0021-pseudonyms.md) gives the loading a deposit nobody in which is named any more. Between the two stand a French common core (ICD-10 as the ATIH extends it, CCAM, PMSI codes) and a model whose meaning rests on a vocabulary that OHDSI publishes, renews about twice a year, and that each site obtains under its own licences.

The check-list asks that identifying data be stored apart (5.2.1.1, 5.8), that data be pseudonymised before it enters (SEC-PSE-1.4), and that only what was checked enters (5.1, 5.2.1.2, 5.2.2, 8.3.2, SEC-PSE-4, SEC-LOG-6.1, SEC-LOG-6.2).

## Decision

**Two schemas.** `core` keeps every row a source deposited, pseudonymised, under the dictionary's own names. `omop` is worked out from `core` and the vocabulary, and from nothing else. It can be thrown away and made again, when the site renews its vocabulary or a rule is corrected, without asking a source for anything. An event's number in `omop` is that of its row in `core` times a hundred, plus a rank: any result leads back to its row and its deposit. The price is room on disk: `core` adds a little less than half of what the same rows take in `omop`.

**What a source says of a patient replaces what it had said of them**, as [ADR 20](0020-deposit-format.md) has it, and touches neither another source's rows nor another patient. The OMOP rows of these patients are then made again, whole, in the same transaction. A source's deposits are loaded in the order they were extracted in: an older one is refused. A stay the hospital has given to another patient takes along whatever any source said of it.

**The whole of OMOP 5.4, with nowhere to name anyone.** Every table and field of the model exists, so that no tool misses one. Those that could hold a name, an address, a whole date of birth, a serial number or free text are held empty by the database itself, notes included: their owner cannot write there either. A person, a visit and a provider bear a pseudonym as their source value, and nothing that is not one is taken. Opening one of these fields takes a migration that someone reviews.

**The product writes no concept's number.** A code is looked up in the vocabulary the site loaded: ICD-10 in its French edition then in the WHO's, CCAM, LOINC, ATC, UCUM. A value of the dictionary's lists is looked up by the name OHDSI's documentation gives its concept. The site's own `source_to_concept_map` comes before both, under the names `transforms/2_concepts.sql` lists. A code with several standard meanings gives a row for each, as OMOP asks. A code with none keeps its text and gets concept 0. A wrong number cannot be written by mistake, since none is written.

**Plain SQL, in one transaction.** The transformation is three files a data engineer reads in order. dbt was considered: Debian does not package it, it commits table by table where a deposit must be loaded whole or not at all, and three files need no scheduler. The question comes back with the indicators of phase 4.

**Numbers say nothing of the hospital's.** People, stays and professionals are numbered in the order of their pseudonyms, which is random, and rows follow their person. Numbered as the file is, they would follow the order of the hospital's own numbers.

**Two accounts**, which the nominative zone does not know: one loads, and cannot change the vocabulary or take back what the register of deposits says; the other reads `omop`, and nothing of `core`.

## What was not chosen

- **OMOP 5.5**, published in August 2026, adds columns and tables to 5.4 and takes none away. The national guide the dictionary comes from maps its data to 5.4. Going up is a migration that adds columns.
- **Foreign keys to the vocabulary**, which OHDSI proposes: they would forbid replacing it whole, and loading before it is there.

## Consequences

- Without a vocabulary everything loads and nothing has a concept. A vocabulary has no command to load it yet; `rebuild` applies one once it is there. Note, 2026-12-12: deploying applies the one the site gives ([ADR 25](0025-vocabulary.md)).
- OMOP holds the French acts and, when this was written, its documentation says that it maps none of them to a standard concept. Until the site maps the ones it studies, they are found by their CCAM code. The same goes for routes, modes of admission and discharge, and the PMSI's types of diagnosis, for which no published name could be checked.
- A diagnosis goes to conditions, or to observations when that is what its concept is. A meaning of any other kind is not followed, and the diagnosis stays a condition without a concept.
- A patient still in hospital gets the day of the extraction as the end of their stay, as OMOP asks, and no hour of end.
- Two systems that both deposit the same result give it twice: nothing in the format says that they are one.
- The tables of eras, and the one that describes the warehouse (`cdm_source`), are empty.
- No role installs the warehouse yet, and nothing proves on a site that the intake alone writes there: the points above are answered in part. Note, 2026-12-12: its database is now installed on its server, and opens to the intake zone alone ([ADR 23](0023-zone-databases.md)); the service of that zone loads it ([ADR 24](0024-intake-service.md)).
- Loading the 1.4 million rows of 20,000 made-up patients took 26 seconds on a laptop, with the database in memory, and working all of `omop` out again 10 seconds. A deposit is never held whole in the loader's memory.
