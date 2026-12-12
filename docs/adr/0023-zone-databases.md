# 23. Each zone's database on its own server, and the product's code on the hosts

Status: accepted; carries out on the hosts what [ADR 21](0021-pseudonyms.md) and [ADR 22](0022-warehouse.md) write

## Context

The table of correspondence and the warehouse are two databases that no server and no account may share (5.2.1.1, 5.8, SEC-LOG-5). Their tables are made by the product's own code, which until now ran on the machine that deploys and nowhere else. A host has no access to the Internet, and its operator expects security corrections to come the way all the others do.

## Decision

**One role runs every PostgreSQL server of the platform**: the nominative zone's, the warehouse's and the identity provider's. It is Debian's own package, set up in one place: TLS within the policy, no password, and a certificate renewed with its host's. A role that needs a server says who comes in, and nothing else does.

**A host is let in by its certificate, as one account.** The intake zone signs in to the nominative zone's database as the account that files identities, and to the warehouse as the account that loads it. The server checks the certificate against the site's authority, the address it comes from, and the one account it opens. Its administrator comes in from the server itself, as its system account. The accounts that read (re-identification, studies) exist and sign in to nothing until the services they are for exist. Note, 2026-12-12: the one for re-identification signs in since [ADR 30](0030-reidentification-door.md), by a certificate of its own that opens nothing else.

**A zone's tables belong to an account that administers nothing.** It is not the server's administrator and nobody signs in as it. The one function that answers with identities runs with its owner's rights: these are now the rights on that database, and not on the server.

**The product's code goes to a host as one file, run by Debian's Python with Debian's libraries.** The machine that deploys makes it from the code it deploys with; the same code makes the same file, byte for byte. What the hosts run therefore follows Debian's versions, older than those the deploying machine locks, and the tests of what runs there are run with both (`make test-hosts`).

**What a server has to say goes to the journal**, hence to the trace store: who came in, who was turned away, what failed. It writes neither the row a statement failed on nor the statement. A conversion that fails quotes the value in its very message: the errors of the two accounts that bring rows in therefore go back to their caller, and the server writes none of them.

**Both databases are saved like the rest of the platform's state** ([ADR 16](0016-backups.md)), and a rehearsal loads each dump apart and counts its rows.

## What was not chosen

- **A package or a virtual environment of the product's own** would carry its own copies of the libraries, whose corrections would then wait for a release of the product.
- **A container image** needs a registry on the site and a second way to bring corrections in. [ADR 3](0003-platform-baseline.md) keeps containers for the workspaces.
- **A password for each account**, kept in the secrets store, would be one more secret to renew where each host already holds a certificate that renews itself.
- **PostgreSQL's audit extension** (pgAudit) writes what people read. Nobody reads anything yet: it comes with the workspaces, whose traces it is for.

## Consequences

- The flow matrix gains four flows: from the intake zone to each database, and from each database's host to the site's storage, which must now let these two hosts in as well.
- Whoever administers a server can read its database: the nominative zone's holds sealed values and not their keys, the warehouse's holds pseudonymised data in the clear.
- What an administrator types at the server's own prompt may be quoted by an error it causes. Their session is recorded in any case ([ADR 15](0015-administrators-access.md)).
- No service of the platform loads a deposit on a site yet. The doors are there, and the intake zone is proven to be the only one that opens them.
- A site gives a server made for it more memory through `database_settings`: Debian's defaults suit a small one.
- A dump is whole every night. That of a warehouse of 20,000 made-up patients (1.4 million rows, 429 MB of database) took 4 seconds on a laptop, with the database in memory, and 35 MB; it loaded again in 3. A site whose night no longer holds its dump has to come back to this choice.
