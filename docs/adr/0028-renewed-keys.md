# 28. The keys of the table of correspondence are renewed by a run that can be taken up again

Status: accepted; completes [ADR 21](0021-pseudonyms.md), which draws these keys, and [ADR 24](0024-intake-service.md), which hands them over

## Context

Two keys open the table of correspondence: one seals identifiers and identities, the other finds them. They were drawn once, for the life of the warehouse. Someone who could read them leaves, or a server that held them is no longer trusted: the hospital has to be able to change them, and nobody may lose their pseudonym by it, for the warehouse knows them by nothing else.

## Decision

**A playbook renews them** (`renew.yml`), when the hospital decides. It draws two new keys, files them in the secrets store as its next version, and has every row of the table, and of the register of oppositions, read with the keys of before and sealed with the new ones. Pseudonyms do not change, so the warehouse is not concerned.

**One transaction.** The table is under one pair of keys or under the other, never both. It waits for a deposit being loaded; those that come meanwhile are taken, and wait.

**The table says which keys it is under**, and the store keeps the versions of before. A run first asks the table. If it is not under the newest keys, a renewal was cut short, or the table was brought back from a backup older than the last one: it is put under the newest, and no others are drawn. Running the playbook again is always the answer.

**The store is saved before anything is sealed with the new keys.** Were it lost between the two, nothing would open the table any more. What the backups take is a copy of the store made while it is stopped ([ADR 16](0016-backups.md)), so the run makes that copy again, opens the store with the administrators' shares, and waits for a backup to take it. If any of this fails, the run stops there, with the table as it was.

**The right to read every identity is lent for the run.** The service of the intake zone files identities and cannot read them back. An account nobody signs in as holds that right; the administrator of the database lends it, the run takes it inside its transaction, and it is taken back whether the run succeeded or not. Each deployment takes it back too, if a run was stopped before it could. The database keeps a line of each renewal: when, and how many rows.

## What was not chosen

- **Renewing on the nominative zone's host**, where the table is: the keys would come there, and have never been.
- **Two keys valid at once, each row saying which it is under**, renewed as rows change. It spares the long run, and leaves for years rows that the keys one wanted to be rid of still open.
- **A key that seals the keys**: changing it does not change what opens the table.
- **A renewal on a calendar.** It reads every identity, and a run that does is one that somebody decides and looks at. The hospital's procedure for its keys says how often.

## Consequences

- The backups made before a renewal open with the keys of before, 63 days at most ([ADR 16](0016-backups.md)). When these were read by someone who should not have, those backups are to be deleted too.
- The store keeps ten versions of a secret. A table brought back from a backup older than the tenth renewal could not be opened.
- While a run lasts, the intake zone's host could read every identity, as whoever holds that host and the keys always could of the deposits it receives.
- Sealing again 100,000 made-up people and 155,000 stays takes five seconds on a laptop, as long as filing them did.
