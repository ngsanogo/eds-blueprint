# Licence policy

EDS Blueprint is open source and takes in only open-source software: a
component is accepted when its licence is one the
[Open Source Initiative approves](https://opensource.org/licenses).

This file says what the project does and what it checks before taking a
component in. It is not legal advice, and it does not replace reading a
component's own licence before using or redistributing it.

## Rules

1. **Product licence** — EDS Blueprint itself is under [MIT](LICENSE), and
   nothing else.
2. **What the roles install** — a component joins the roles under `deploy/`
   only under an OSI-approved licence.
3. **Dependencies** — a library joins what the package requires, at build or
   at run time, only under an OSI-approved licence.
4. **No source-available licence** — no code and no recommended server under
   a licence the OSI has not approved, including (non-exhaustive): **SSPL**,
   **BSL**, **SUL**, **Fair Source**, **Commons Clause**, **Elastic
   License**, proprietary SDKs, commercial “Pro” editions, or “free for
   non-commercial / evaluation only” terms.
5. **No paid feature** — what the project writes is in this repository, under
   its licence.
6. **No guess** — a component whose licence is unclear stays out until it has
   been read and found on https://opensource.org/licenses.

The repository contains none of the third-party software below and does not
redistribute it. A host takes Debian's packages from the site's mirror; the
software Debian does not package is fetched from its publisher by the
deploying machine and checked against one lock,
`deploy/roles/software/vars/main.yml`, where each entry names its version and
its licence ([ADR 7](docs/adr/0007-software-supply.md)).

## Interoperability

Connecting **to** a proprietary system the hospital already runs (its
directory, for example) is allowed **only** through an OSI-licensed client the
platform installs or configures. The project ships no proprietary server, no
driver under a non-OSI licence and no commercial “Pro” edition.

## What a host runs

The roles under `deploy/` install these and nothing else. Versions are those
of the lock and of Debian 13, and are not repeated here.

| Piece | Component | Source | Licence |
| --- | --- | --- | --- |
| Operating system | Debian 13 | the site's mirror | each package's, as recorded by Debian |
| Filtering | nftables | Debian | as recorded by Debian for the package |
| Traces | rsyslog, rsyslog-relp | Debian | as recorded by Debian for the packages |
| Recorded sessions | sudo | Debian | as recorded by Debian for the package |
| Certificates | OpenSSL | Debian | Apache-2.0 |
| Internal PKI | step-ca, step-cli | the lock | Apache-2.0 |
| Secrets | OpenBao | the lock | MPL-2.0 |
| Identity | Keycloak | the lock | Apache-2.0 |
| Identity's runtime | OpenJDK 21 (`openjdk-21-jre-headless`) | Debian | GPL-2.0-only WITH Classpath-exception-2.0 |
| Databases: identity's, the nominative zone's, the warehouse's | PostgreSQL | Debian | PostgreSQL |
| What runs the product's code on a host | Python 3.13 and the packages of the libraries below | Debian | as recorded by Debian for the packages |
| Backups | Kopia | the lock | Apache-2.0 |
| Backups' transport | OpenSSH client | Debian | as recorded by Debian for the package |

"As recorded by Debian" means the package's `copyright` file, which is the
reference where this table gives no identifier.

No container engine is in this list: the roles run no container on a host.

## What the package requires

| Dependency | Licence |
| --- | --- |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| Jinja2 | BSD-3-Clause |
| psycopg | LGPL-3.0-only |
| pydantic | MIT |
| PyJWT | MIT |
| PyYAML | MIT |
| Starlette | BSD-3-Clause |
| uvicorn | BSD-3-Clause |

`uv.lock` holds the complete list, with what those eight require in turn.
psycopg is used as it is published, as a library the package imports: its
LGPL asks nothing of the package's own code, and this repository holds no copy
of it.

## What the repository quotes

One file is adapted from another project's, and keeps its licence:

- **The OMOP Common Data Model 5.4**
  (`src/eds/warehouse/migrations/0001_omop.sql`), from the definition for
  PostgreSQL that Observational Health Data Sciences and Informatics (OHDSI)
  publishes under the [Apache License 2.0](LICENSES/Apache-2.0.txt). The file
  says what was changed. No concept and no vocabulary of OMOP is in this
  repository: each site obtains them from OHDSI, under the licences of those
  who hold them.

The data dictionary (`src/eds/intake/dictionary.yaml`) is drawn from
publications that are not software.

- **The common core of French hospital warehouses**, in two FHIR
  implementation guides by Assistance publique – Hôpitaux de Paris that the
  dictionary names: the names of tables and fields, the analyses and their
  units, and the situations that inspired the made-up deposits. The licence
  file of each guide names HL7's FHIR licence, Creative Commons CC0.
- **LOINC**: the codes of those analyses, with labels of the project's own.
  This material contains content from LOINC (https://loinc.org). LOINC is
  copyright © Regenstrief Institute, Inc. and the Logical Observation
  Identifiers Names and Codes (LOINC) Committee and is available at no cost
  under the license at https://loinc.org/license. LOINC® is a registered
  United States trademark of Regenstrief Institute, Inc.

## On the deploying machine and in development

- **Ansible** (`ansible-core`, GPL-3.0-or-later) runs on the machine that
  deploys. The platform calls it as a program and never ships it; its roles
  and playbooks are files Ansible reads.
- **The development tools** pinned in `mise.toml` and `uv.lock` (among them
  uv, ruff, mypy, pytest, ansible-lint, actionlint, zizmor, shellcheck and
  Gitleaks) are open-source programs the project runs and never ships.
- **The lab and the tests** need a container engine with Compose, and they are
  the only parts of the repository that do. Both call `docker compose`: Docker
  Engine with its Compose plugin (both Apache-2.0) is enough, and no
  proprietary desktop product is required. The lab's images are built from
  Debian 13 and are not published. The tests run PostgreSQL's official image
  (PostgreSQL licence).

## Out of the default path

| Product or pattern | Why |
| --- | --- |
| Object stores or “community” editions under SSPL, BSL or a similar licence | Not an OSI-approved licence |
| A proprietary desktop runtime as the only way to install | No open-source path |
| Commercial spreadsheet or analytics “Pro” libraries | Proprietary |
| Licence servers, phone-home entitlement checks | Paid-feature pattern |
| Telemetry on by default | Privacy; any SDK must be OSI-licensed, opt-in, and only when the operator points it somewhere |

A component under a strong copyleft licence (the AGPL of some reporting front
ends, for instance) is not ruled out by this policy. Its terms for running,
linking and redistributing are read before it joins the lock, and the choice
is recorded in a decision under [`docs/adr/`](docs/adr/).

## Reporting a licence concern

If you believe a dependency or a component fails this policy, open an issue,
or use the private form named in [`SECURITY.md`](SECURITY.md) when the matter
should not be public yet.
