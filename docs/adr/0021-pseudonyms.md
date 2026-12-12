# 21. Pseudonyms are drawn at random, and what they replace is sealed apart

Status: accepted; carries out the intake's and the nominative zone's part of [ADR 2](0002-seven-zones.md)

## Context

No number the hospital uses may identify anyone in the warehouse (SEC-PSE-1). A pseudonym takes its place, unique, used by one warehouse only, and produced either by a cryptographic hash that resists a brute-force search or by a cryptographic random generator. Data already pseudonymised elsewhere gets a new one (SEC-PSE-2), professionals too (SEC-PSE-3). It is done before the data enters the warehouse. When the link back to people is kept, it is separated from the pseudonymised data by cryptographic means (SEC-LOG-4), reached through other accounts (SEC-LOG-5), and used for the purposes the référentiel lists (5.5).

A hospital's patient numbers are few and follow each other. Anyone who can compute a pseudonym from a number can compute them all.

## Decision

**A pseudonym is 128 bits drawn at random**, the first time an identifier is met, and found again ever after in a table of correspondence. Nothing of the identifier goes into it. A keyed hash would need no table, and would make one key, kept for as long as the warehouse lives, enough to name everyone in it. Not a random UUID either: it holds 122 bits.

**One numbering, one person.** The same number means the same patient in every source that declares the same `numbering` in the site's catalogue of sources, and in those alone. Two systems of a hospital that share its permanent patient number name one numbering, and their data meets in the warehouse. A past research, or another establishment, names its own. It has no default: two sources wrongly taken for one would mix the records of different patients, and nothing afterwards would tell.

**The intake parts an accepted deposit in two.** The dictionary already says what reaches the warehouse of each field ([ADR 20](0020-deposit-format.md)). Whatever does not, with the coded sex and the whole date of birth, is the patient's identity and goes to the nominative zone. What is left, with pseudonyms in place of identifiers and a year in place of a date of birth, is the only thing the loading of the warehouse will be given: it is a type of its own, which one function makes from a deposit the check accepted. The dictionary's rules now refuse a field that would go to neither side.

**What the table keeps is sealed before it gets there**, by the intake, with two keys drawn apart that the database never receives:

- AES-256-GCM seals each identifier and each identity, for the row it belongs to: copied to another row, it does not open;
- HMAC-SHA-256 gives each identifier a mark, which finds its row again.

As the project reads it, ANSSI's guide (ANSSI-PG-083 v3.00, 2.1.2.1 and 2.1.3) names both mechanisms as following its rules, and recommends that encryption not be deterministic: that is why a mark stands beside each sealed value, instead of one encryption that always gives the same text. A 96-bit nonce is drawn for each value, so what did not change is not sealed again. The table also remembers which keys it was begun with, and refuses others: with a wrong key every identifier would look new, and everyone would silently get a second pseudonym.

**Two accounts, each with its part.** The account that files identities cannot read them back, nor delete them (note, 2026-12-12: but by two functions, for whoever opposes being in the warehouse and for them alone: [ADR 26](0026-oppositions.md)). The account that re-identifies has no right on the tables (note, 2026-12-12: what follows is replaced by requests that a second person accepts, [ADR 29](0029-requests.md)): it calls one function, which takes a purpose among those the référentiel gives and the reference of a recorded request, writes both in a register with the caller's account, the time and the number of people, and only then answers. A caller who undoes its transaction undoes that line of the register; the server's log, which says the same, it cannot undo.

**A deposit is filed whole or not at all, one at a time, and twice without harm.** What fails later, in the warehouse, can be done again from the start. An identity is replaced only by one its source checked as late or later. A stay the hospital gives to another patient keeps its pseudonym and changes hands.

**PostgreSQL, and SQL written as such.** The database is the one Debian ships ([ADR 3](0003-platform-baseline.md)). Its tables, functions and rights are numbered SQL files applied in order, each once: an auditor reads there who can do what. Python reaches it with psycopg, which Debian packages too; the standard library has no PostgreSQL client. No object-relational layer stands between the two.

## Consequences

- Losing the table, or its keys, loses the link to people for good: no pseudonym can be computed again, and the next deposit would give everyone a new one. Both are saved, apart from each other, when the zone is installed.
- What the database shows in the clear: that a pseudonym exists, the name of its numbering, how many stays it has and which, and the day its identity was last checked. Whoever holds both the database and the keys reads everything. In the smallest format the intake and the nominative zones share a host, and so the keys and the table.
- Someone known under two numbers has two pseudonyms, in two numberings or in one. The deposit format has no way to say that a hospital merged two records: the one that disappeared stays in the warehouse until it is erased.
- Several points of the check-list are answered in part only. No role installs the nominative zone yet, and the keys have no procedure of renewal: each comes with the deployment. Note, 2026-12-12: its database is now installed on its server ([ADR 23](0023-zone-databases.md)), and its keys drawn, kept and handed over by the service of the intake zone ([ADR 24](0024-intake-service.md)); a playbook renews them ([ADR 28](0028-renewed-keys.md)).
- The tests run these files on a real PostgreSQL of the version Debian 13 ships, in a container started for them: `make check` needs a container engine, as the lab already did.
- Filing 100,000 made-up patients and their 155,000 stays took 7 seconds on a laptop, and reading their seven million pseudonymised rows 25 seconds, in 180 MB.
