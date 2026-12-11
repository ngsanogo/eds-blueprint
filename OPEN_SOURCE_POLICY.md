# Open-source and legal-safety policy

**Goal:** use, ship, and recommend **100% open-source** building blocks —
[OSI-approved](https://opensource.org/licenses) licenses — so contributors and
operators do **not** take on avoidable copyright or license litigation risk.

This is a **hard product rule**, not a slogan. The same bar lives in the
workspace rule `open-source-only` for agents.

## Rules (MUST)

1. **Product license** — EDS Blueprint itself is **MIT** only.
2. **Default stack** — every component in the official `deploy/` path MUST be
   OSI-approved and redistributable under terms compatible with MIT.
3. **Dependencies** — libraries we vendor, bundle, or require at build or
   runtime MUST be under an OSI-approved license compatible with MIT
   redistribution of this project.
4. **No source-available traps** — do **not** add code or recommended servers
   under non-OSI “open” licenses, including (non-exhaustive): **SSPL**, **BSL**,
   **SUL**, **Fair Source**, **Commons Clause**, **Elastic License**,
   proprietary SDKs, commercial “Pro” editions, or “free for non-commercial /
   evaluation only” terms.
5. **No paid feature locks** in our code — capabilities are open or on the
   public roadmap once one exists.
6. **Refuse to guess** — if a license is unclear, treat it as **blocked** until
   verified against https://opensource.org/licenses.

Software hosts install outside Debian comes from one lock
(`deploy/roles/software/vars/main.yml`): each entry names its licence
([ADR 7](docs/adr/0007-software-supply.md)).

## Allowed exception — interoperability

Connecting **to** a proprietary system the hospital already runs (for example a
directory, a DPI export, or a package mirror) is allowed **only** via an
**OSI-licensed client** we ship or configure. We do **not** redistribute
proprietary servers, drivers with non-OSI EULAs, or commercial “Pro” editions.

## Official default stack (OSI)

| Piece | Choice | License |
| --- | --- | --- |
| Platform | EDS Blueprint | MIT |
| Host OS | Debian 13 | DFSG / various OSI |
| Database | PostgreSQL | PostgreSQL License |
| Identity | Keycloak | Apache-2.0 |
| Secrets | OpenBao | MPL-2.0 |
| Internal PKI | step-ca / step | Apache-2.0 |
| Containers | Podman (rootless) or Docker Engine / containerd | Apache-2.0 / MPL / etc. |
| Toolchain | mise, uv | MIT / Apache-2.0 |

The deploying machine also runs Ansible, ansible-lint and yamllint (GPL-3.0).
The platform calls them as programs and never ships them; its roles and
playbooks are files they read.

**Prefer** Docker Engine CE, Podman, or rootless containerd — not a proprietary
desktop product as a **requirement**. Documented alternatives are fine.

## Explicitly out of the default path

| Product / pattern | Why |
| --- | --- |
| Non-OSI object stores or “community” editions with SSPL/BSL traps | Legal surface |
| Proprietary desktop-only runtimes as the only install path | Lock-in + EULA risk |
| Commercial spreadsheet or analytics “Pro” libraries | Proprietary |
| License servers, phone-home entitlement checks | Paid-lock pattern |
| Telemetry on by default | Privacy; any SDK must be OSI, opt-in, and only when the operator points it somewhere |

Mind AGPL when choosing a BI front end later (for example Metabase): AGPL can be
compatible with how we *run* a tool, but redistribution and linking rules must
be checked before it joins the lock.

## Reporting a licence concern

Open a private security advisory or mail the maintainer listed in
[`SECURITY.md`](SECURITY.md) if you believe a dependency or recommended
component fails this policy.
