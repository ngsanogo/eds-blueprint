# Security policy

EDS Blueprint is built to hold health data. A vulnerability here can expose
patients: please report it privately.

## Reporting a vulnerability

Please report (suspected) security vulnerabilities to
[ngsanogo@proton.me](mailto:ngsanogo@proton.me), or privately through GitHub:
[report a vulnerability](https://github.com/ngsanogo/eds-blueprint/security/advisories/new).
Do not open a public issue.

- You will receive an answer within 7 working days.
- If the issue is confirmed, a fix is released as soon as its complexity
  allows, and the advisory is published with it.
- **Never include real patient data** in a report. A description, the affected
  version or commit, and steps to reproduce on **synthetic** data are enough.

If you believe an issue is already being exploited in the wild, say so in the
first private message so triage can jump the queue.

## Supported versions

The project is in early development and has no tagged release yet. Until the
first release, only the `main` branch receives fixes. After 1.0, security
fixes go into the next release; the latest release is the only one supported
unless release notes say otherwise.

## Scope

In scope: flaws that let an untrusted person break confidentiality, integrity,
or availability of a platform instance or of data it holds — for example
authentication bypass, privilege escalation across zones or profiles, injection
into templates or Ansible inputs, secret exposure, weakened TLS or filtering,
or unsafe defaults an operator cannot reasonably be expected to catch.

Also in scope: the way this repository deploys and configures third-party
software. A vulnerability in a third-party component itself belongs with its
maintainers; tell us as well if the platform's configuration makes it
reachable.

Out of scope (report only if you believe the product makes them worse than the
platform already allows):

- Weaknesses that need physical access, a compromised workstation, or a
  malicious browser extension already running as the signed-in person.
- Issues that need the operator to disable TLS verification, share unseal
  shares, or publish administrator credentials.
- Denial of service that only exhausts CPU, memory, or disk on a machine the
  attacker can already reach with the same cost as any network client.
- Social engineering of instance administrators.
- Findings that exist only in the local lab on loopback with its synthetic
  inventory.

## Incident response

When a report or an alert looks real:

1. **Triage** — the maintainer listed in
   [`.github/CODEOWNERS`](.github/CODEOWNERS) opens a private advisory (or
   replies on the existing one), confirms severity, and decides whether a fix,
   a workaround, or a documentation change is enough.
2. **Fix** — work stays in a private advisory fork or a local branch until a
   release is ready. Public issues and pull requests must not describe the
   exploit.
3. **Disclose** — publish the advisory with the fix, and mention the operator
   impact in the release notes when a version is cut.
4. **Notify** — GitHub Security Advisories and the release notes are the
   channels.

## What the repository already enforces

- Continuous integration runs `make check` (lint, types, tests, registry,
  gate), Gitleaks over history, CodeQL (`security-extended` for Python), and
  dependency review on pull requests ([ADR 14](docs/adr/0014-ci-supply-chain.md)).
- Hosts never download third-party software: the deploying machine checks it
  against a lock ([ADR 7](docs/adr/0007-software-supply.md)).
- Flows are declared once; nftables is generated and proven
  ([ADR 6](docs/adr/0006-flow-matrix.md)).
- Secrets refuse to start when missing; logs hold identifiers and actions,
  never a patient's name in the clear.

Private GitHub secret scanning needs GitHub Advanced Security on a private
repository; until the repository is public or that product is purchased,
Gitleaks in CI remains the history scan.
