# How the platform is built today

This page says what the repository holds now. It is the place to start for whoever installs the platform, audits it or changes it. Why each choice was made, and what was turned down, is in the [decisions](adr/), which are kept as they were taken: where a decision and this page differ, this page is right, or it is a fault to report.

What a point of the check-list asks, and what proves it, is in the [registry](../compliance/README.md).

The platform is in early development. No data-protection officer, lawyer or security auditor has reviewed it: do not load real patient data.

## In short

A hospital gives the platform a few blank Debian 13 hosts, the addresses of its own services, and the name of who does what. One Ansible playbook, run from an administrator's machine, turns them into a warehouse of pseudonymised data in OMOP CDM 5.4. The hosts never go to the Internet: the machine that deploys fetches what the hospital's mirror of Debian does not have, or is handed it ([ADR 7](adr/0007-software-supply.md)). Each host runs ordinary services of systemd, from Debian's packages or from a short list of checked files: no container, no cluster ([ADR 35](adr/0035-platform-base.md)).

## Zones and hosts

The platform is seven zones ([ADR 2](adr/0002-seven-zones.md)). The inventory says which host carries which.

| Zone | What runs there today | Roles |
| --- | --- | --- |
| `admin` | The bastion, the only way in for administrators | |
| `services` | The site's certificate authority, the secrets store, the identity provider with its database, the collector of traces and of administrators' sessions | `secrets`, `identity` |
| `intake` | The sources' door, what checks, pseudonymises and loads their files; the restricted team's door; what writes to the data-protection officer | `intake`, `reidentification`, `officer` |
| `nominative` | The database that says who is behind a pseudonym, and who asked to know | `database` |
| `warehouse` | The database of what was deposited and of OMOP, the vocabulary, the weekly reports on both; the services that keep the projects' workspaces and copy to them | `database`, `vocabulary`, `completeness`, `workspaces` |
| `workspaces` | The database where each project has its own schema and its members' accounts, R and Python; what is asked to leave them, with the checks and the decision. Nobody signs in there yet | `database`, `workspaces` |
| `airlock` | Nothing yet: the pages by which a file will leave. Their rule is already in the workspaces' database | |

Every host, whatever its zone, also has its filtering (`filtering`), its certificate (`pki`, which makes the authority on `services`), its traces sent away (`traces`, which keeps them there), its administrators' access (`administration`, the bastion included) and, if it holds something, its backups (`backup`). `software` installs for the others what Debian does not package.

Two pairs of zones may share a host, and no other ([ADR 41](adr/0041-zones-on-a-host.md)):

- `intake` and `nominative`: what makes pseudonyms, and who is behind them;
- `workspaces` and `airlock`: a project's data, and its way out.

An inventory that mixes any other two is refused before anything is installed (`eds network flows`). The smallest site is therefore five hosts: `admin`; `services`; `intake` with `nominative`; `warehouse`; `workspaces` with `airlock`.

## What goes between them

Every flow is declared in one file, [`flows.yaml`](../src/eds/network/flows.yaml), with its purpose and what protects it ([ADR 6](adr/0006-flow-matrix.md)). Each host's nftables rules are generated from it, refusing everything else in both directions. Between two hosts of the platform there is only SSH or TLS; names, time and signed packages are the only cleartext, to the hospital's own services.

```mermaid
flowchart LR
  source-systems[Source systems] -- deposits, SFTP --> intake
  workstations[Workstations] -- the restricted team --> intake
  workstations -- everyone who signs in --> services
  admin-workstations[Administrators] -- SSH --> admin
  admin-workstations -- a certificate for the day --> services
  subgraph platform [The platform]
    admin
    services
    intake
    nominative[(nominative)]
    warehouse[(warehouse)]
    workspaces[(workspaces)]
    airlock
  end
  intake -- identities --> nominative
  intake -- pseudonymised rows --> warehouse
  warehouse -- what each project is given --> workspaces
  intake -- who signs in at the team's door --> services
  intake -- medical emergencies --> mail-relay[Mail relay]
  services -- people's accounts --> directory[Hospital directory]
  services -- encrypted backups --> backup-storage[Backup storage]
  nominative -- encrypted backups --> backup-storage
  warehouse -- encrypted backups --> backup-storage
  workspaces -- encrypted backups --> backup-storage
```

Every host also sends its traces and its administrators' sessions to `services`, renews its certificate there, is reached by administrators from `admin`, and may reach the hospital's own servers for names, the time and Debian's packages. Pointing the hosts at those servers is the site's to do.

## The way of a deposit

1. A source writes its files over SFTP in a folder of its own, under a closed format ([ADR 20](adr/0020-deposit-format.md)), and the manifest last.
2. One service copies the deposit out of the source's reach and empties the folder. It reads nothing of it and has no key ([ADR 24](adr/0024-intake-service.md)).
3. Another checks every value against the data dictionary. Whatever is not declared has the whole deposit refused, with a report that names lines and fields, and never a value. A site may let a small share of faulty rows be set aside instead, and the report counts them.
4. Who opposed is left out ([ADR 26](adr/0026-oppositions.md)), and so is what is older than the site keeps ([ADR 27](adr/0027-retention.md)).
5. Identities go to the nominative zone, sealed, and come back as pseudonyms drawn at random ([ADR 21](adr/0021-pseudonyms.md)). Rows that bear only pseudonyms go to the warehouse.
6. There, what the source says of a patient replaces what it had said of them in the schema `core`, and that patient's rows are worked out again in the schema `omop`, in the same transaction ([ADR 22](adr/0022-warehouse.md)), with the vocabulary the site obtained ([ADR 25](adr/0025-vocabulary.md)). A new vocabulary works the whole schema out again beside the one being read, whose place it takes at once ([ADR 36](adr/0036-omop-made-apart.md)).
7. The source reads what became of its deposit in its own folder. Nothing of the files stays more than a day.

Every night, what is too old goes from both zones, with the identity of whoever has nothing left.

## What a project is given

A site declares its projects in one file beside its inventory: the committee's opinion and its reference, the last day, whom and which days the project is about, the columns and the codes it asks for, its members ([ADR 38](adr/0038-projects.md)). `eds projects` prints it for the committee, and the deployment checks it before any host is touched.

1. Every night, the warehouse's host copies to the project's schema what it may have, under pseudonyms and numbers drawn for that project alone. Who is who stays in the warehouse. The workspaces' host has no way to it.
2. Every minute, whoever is no longer in what studies read is taken out of every workspace, and every workspace is brought back to the file: an ended project loses its data, its accounts and who was who in it, a former member their account.
3. A member has one account for each project, and what it asks is recorded (pgAudit). Those accounts exist and open no session yet: the members' door is to come.

## What may leave a workspace

Nothing does yet: the pages are to come. Their rule is written, and held by the workspaces' database ([ADR 37](adr/0037-airlock.md)).

1. A member asks for a table to leave, as text, and names the columns that say how many people each line is about. The database reads it, writes it again from its cells, and keeps that.
2. It looks for what may point to someone: a title or a value that looks like an identifier, no column of counts, a count from 1 to 10, a minimum or a maximum, a formula. What it finds puts the table in quarantine. It cannot say that a table is anonymous, and the report says so.
3. Someone else, who reads the table, accepts or refuses it, and writes why to let out what is in quarantine. Only then may the member take it, for a week. The register of what was asked, decided and taken is kept.

## The way back to an identity

Identities are looked up by one small team, at a door of its own ([ADR 30](adr/0030-reidentification-door.md)). No database account reads both them and the warehouse, and today nobody signs in to the warehouse's database, nor to the workspaces': services do. One member records a request: a purpose, a reference, and whom it is about. Another accepts it. Only then, for a week, can the first one see what was asked. That rule is in the nominative zone's database, not in the pages; the database takes the door's word for who its user is, so that whoever held the door's account and the keys could pass for two people, and its log would still say what they did. The register there keeps each request, its decision and every consultation; whom it was about is erased once it closes ([ADR 29](adr/0029-requests.md)).

The same door answers the people who exercise their rights ([ADR 31](adr/0031-rights.md)): the copy someone asks for is put together on its host, in memory, and goes when the request closes. It also finds whom a study may write to from medical criteria ([ADR 32](adr/0032-recontact.md)), and has the data-protection officer told of each medical emergency ([ADR 33](adr/0033-emergency-alert.md)).

## Who comes in, and how

- **People** sign in at one identity provider, Keycloak, with the account they have in the hospital's directory and a second factor ([ADR 12](adr/0012-identity-provider.md), [ADR 17](adr/0017-establishment-directory.md)). What they may do is a profile given on the platform ([ADR 11](adr/0011-entitlement-profiles.md)) by the holders of one of them, `identity-manager`, who may also make an account by hand; no register of who was given what is kept yet; accounts follow one set of rules ([ADR 13](adr/0013-people-accounts.md)).
- **Administrators** are named in the inventory. They sign in at the same provider with an account of the platform's own, never the directory's, and a second factor, get an SSH certificate for eight hours, twelve at most if the site says so, and go through the bastion ([ADR 15](adr/0015-administrators-access.md)). An authority kept offline signs them one, for four hours at most, when the platform cannot. **An administrator is root on every host**, hence could read both the identities and the warehouse: what bounds that is how few they are, the certificate's hours, the bastion, and sudo, which records what their sessions as root show. Those recordings are on a host they administer too: root on the collector can change them, and root on any host can delete that host's backups. Nothing seals either yet; the site keeps its own copies of the storage.
- **Hosts** know each other by certificates of the site's own authority, step-ca, which live a week and renew themselves every day ([ADR 8](adr/0008-internal-pki.md)). The intake host's opens one account in the nominative zone's database, which files identities and cannot read them back, and one in the warehouse's, which reads and writes what is loaded there ([ADR 23](adr/0023-zone-databases.md)). The warehouse host's opens the one that fills the workspaces. The restricted team's door has a certificate of its own, for an account the host's does not open, which reads identities. **The intake zone's host is therefore the one place from which both are reached**: whoever is root there can read both.
- **Sources** have an SSH key each, and a door apart from the administrators'.

## Keys, and who holds them

| What | Where it is | Who else has it |
| --- | --- | --- |
| The site's root authority, and the emergency one | With the administrators, offline, under a passphrase | Nobody |
| The shares that open the secrets store (OpenBao) | With the administrators. The first deployment writes them together: keeping them apart is theirs to do | Nobody: the store starts closed |
| The secrets store's root token, which reads all of it once it is open, and which each deployment uses | With the administrators | Nobody |
| The issuing authority's key, and the one that signs administrators' certificates | The `services` host, each under a password | Nobody |
| Their passwords, and the one that lets a host be given a certificate | The secrets store | The `services` host, in memory, once the store was opened |
| The key that administers the identity provider, and the seeds of people's second factors in its database | The `services` host, in clear, for root and for the provider alone | Its backups, encrypted |
| The two keys of the table of correspondence | The secrets store, renewed on demand ([ADR 28](adr/0028-renewed-keys.md)) | The intake zone's host, in memory. The nominative zone's has them only where the two are one host, as on the smallest site |
| The password of the account that reads the hospital's directory | The secrets store | The `services` host, in memory |
| Each host's key to its backups | With the administrators | That host's root |
| Each host's certificate and key, and the restricted team's door's own | That host | Nobody |

After a restart of the `services` host or of the intake zone's, administrators give back what was in memory with `unlock.yml` ([ADR 10](adr/0010-secrets-store.md)). No disk is encrypted by the platform yet.

## What is kept, and for how long

- **The warehouse and the identities**: as long as the site's catalogue says, twenty years at most, and 63 days more in the backups. The same holds for whoever opposed, was erased or left a project: the backups keep them until they expire, and whoever restores one has them forgotten again.
- **A project's workspace**: until the project's last day. A row that the warehouse destroys leaves with the next copy, seven days later at most: a workspace whose copies fail for that long is emptied.
- **The registers of requests, of oppositions and of exports**: for ever. Each says what was decided, and the second who must not come back.
- **Traces**: every host's journal, at the collector, 270 days unless the site chooses otherwise, and never a year, copies included ([ADR 9](adr/0009-traces.md)). A monthly report says what in them deserves a look ([ADR 19](adr/0019-trace-review.md)).
- **Backups**: every night, encrypted on each host before they leave it, two calendar months, 63 days at most, on the hospital's storage ([ADR 16](adr/0016-backups.md)). A restore can be rehearsed at any time, apart from everything live. Bringing a lost host back from them is done by hand: no playbook does it yet.

## Where the software comes from

From Debian, Java and the Python libraries included, or from the files of [one lock](../deploy/roles/software/vars/main.yml) with their checksums ([ADR 7](adr/0007-software-supply.md)): Keycloak, OpenBao, step-ca and its client, Kopia. The product's own code is Python ([ADR 4](adr/0004-python.md)); it reaches a host as one file, and a few tools that root runs as a script each, which Debian's Python runs with Debian's libraries. Applying Debian's corrections is the site's to do: no role does it yet. What builds and checks the repository is pinned in the same way ([ADR 14](adr/0014-ci-supply-chain.md)).

## How it is proven

Each point of the CNIL's check-list is a file under [`compliance/`](../compliance/) ([ADR 1](adr/0001-compliance-as-code.md), [ADR 18](adr/0018-delivered-state-and-evidence-target.md)). It says whether the point is delivered, in part or not yet, or is the hospital's alone, and names what proves it: [the README counts them](../README.md#what-is-delivered-and-what-is-planned). What is delivered is proven by tests, of the code or of an installation, which they observe and try to abuse. Every change deploys the smallest site in containers, twice, and runs all of them there. Each container has a network of its own, so that filtering is proven there. It shares its machine's kernel: hardening, disk encryption and system audit are not, nor what a service's unit asks the kernel to refuse or to hide, which the lab turns off.

## Where things are

| Folder | What |
| --- | --- |
| `compliance/` | The registry |
| `src/eds/` | The product's code and the command `eds`, by area: `network`, `pki`, `identity`, `entitlements`, `administration`, `intake`, `nominative`, `door` (what every web door of the platform does), `reidentification`, `warehouse`, `projects`, `workspaces`, `airlock`, `traces`, `backup`, `compliance` |
| `deploy/` | The playbooks, the roles, and the lab's inventory |
| `tests/` | The same areas; `tests/deployment/` observes an installation |
| `lab/` | The smallest site, in containers |

## What is not there yet

- On the hosts: hardening of the operating system, encrypted volumes, system audit, and any watch on the software lock for weaknesses found since.
- For the people who work there: the door by which a project's members reach their workspace, the airlock's pages, without which no file leaves, and the portal.
- For those who answer for it: the register of who was given what and its yearly review, the register of violations, the indicators, the record of what people query in the warehouse, the rights of the professionals the data names.
- Against its own administrators: traces and backups that they cannot change, and administrators of the secrets store known by name.

Free text, imaging, genetics and geolocation are out of the first version ([ADR 5](adr/0005-structured-data-only.md)).
