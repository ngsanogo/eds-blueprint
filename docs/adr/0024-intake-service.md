# 24. How a source's files reach the warehouse

Status: accepted; carries out on a site what [ADR 20](0020-deposit-format.md), [ADR 21](0021-pseudonyms.md) and [ADR 22](0022-warehouse.md) write

## Context

A deposit can be checked, pseudonymised and loaded, and each zone has its database ([ADR 23](0023-zone-databases.md)). Nothing on a site did these one after the other, and nothing let a source in. The référentiel asks for collection circuits whose access is controlled and whose transit folders are purged (SEC-ALI-1), on systems that are not those of care (SEC-LOG-1). Deposits are the one moment the platform holds the hospital's identities in the clear.

## Decision

**A source deposits files over SFTP, at a door of its own.** It is an SSH server apart from the administrators', on another port (2222), that the flow matrix opens to the sources' addresses alone. It transfers files and does nothing else. Each source of the catalogue has an account, opened by the keys the site hands over, and confined to its folder. The administrators' door stays what [ADR 15](0015-administrators-access.md) made it: no source reaches its port, and neither door lets in an account of the other.

**A deposit is whole when its manifest is there and nothing moved for a minute.** The manifest is written last. No other signal is asked of the source.

**It is copied out of the source's reach before it is read.** Whoever holds a file open can still write in it, wherever it is moved. What is checked must be what is loaded.

**Two services share the work, and neither could do the other's.**

- One takes deposits and empties the folders. It has the right to read and remove whatever a source wrote, whatever its mode. It has no network and no key, and interprets nothing it copies.
- The other checks, pseudonymises and loads. It reads what a source wrote, so it has an account without any right, which holds the keys of the table of correspondence and the host's certificate for the time of a run.

**Nothing stays a day.** A deposit goes as soon as it is loaded or refused. One that never got its manifest, or that the platform could not load, goes before its day is over, counted from its first file. The service that removes does not depend on the keys, nor on a database.

**The source is answered in its own folder**: a report for its programs and one for its people. It names tables, fields and lines, and never a value. It does not say how many patients the warehouse already knew: one source has no business learning that of another.

**A fault of the platform is not a refusal.** A database that does not answer, or keys that are missing, leave the deposit for the next run, and those of the same source behind it. The service then fails, for the operator to see. An error of the database is told by its code: its message may quote a row.

**The keys of the table of correspondence are drawn once, at the first deployment.** They are filed in the secrets store, saved with it, and given to the host in memory. After the host starts, deposits are taken and wait until the administrators open the store.

## What was not chosen

- **One SSH server for both doors**, with rules by group, is one mistake away from giving a source a terminal, and opens the administrators' port to the systems of care.
- **An HTTP service to send files to** would be a program of ours facing the hospital's network. Every extraction tool already speaks SFTP.
- **Reading the source's database** would give the platform a way into the systems of care, which SEC-LOG-1 rules out.
- **Starting as soon as a file is written** saves minutes on an extraction done once a night, and needs a program that watches. A timer looks every five minutes.
- **A single service** would put the right to read any file, the identities' keys and the reading of files written elsewhere in one process.

## Consequences

- A site declares the addresses of its source systems (`source-systems` in `eds_blueprint_externals`), its catalogue (`intake_sources`) and the sources' public keys (`intake_keys_dir`). Until it has a source, the door lets nobody in.
- A source taken out of the catalogue is shut out at the next deployment: no key, no way in, nothing open. Its account stays, so that its number, and the folder that bears it, never go to another source.
- A source must show an Ed25519 key, or one the platform's policy accepts ([ADR 8](0008-internal-pki.md)): RSA of 3072 bits at least.
- A source of one name sends one deposit of a name at a time, and its deposits are loaded in the order of their names.
- The host needs free space for a copy of the largest deposit it accepts (`intake_largest_gib`, 50 by default). When there is none, the deposit waits and the service says so. Nothing bounds what a source writes before that: one that goes wrong can fill the disk its folder is on, until what it left is removed within the day. A site gives the sources' folder a volume of its own if it wants the host spared.
- Deposits lie in the clear on the host's disk for minutes, at worst a day. Encrypting its volumes is still to come ([ADR 3](0003-platform-baseline.md)).
- Whoever administers the host of the intake zone can read a deposit while it passes, and the keys. Their session is recorded.
