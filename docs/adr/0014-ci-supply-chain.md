# 14. Continuous integration guards the supply chain

Status: accepted

## Context

The platform aims at hospital use under the CNIL référentiel. A change that
introduces a secret, a vulnerable dependency, or a weakened workflow must not
reach `main` unnoticed. The product already runs `make check`, Gitleaks,
actionlint and zizmor locally ([ADR 7](0007-software-supply.md) covers what
hosts install). GitHub Actions must say the same things, without inventing a
second bar.

## Decision

- **One aggregate check from CI.** The workflow exposes `ci-ok`, which passes
  only when every job of that workflow passed. A ruleset requires `ci-ok`, not
  each job by name, so adding a job never means editing the ruleset.
- **Required beside it:** `commits` (Conventional Commits on the
  pull-request title and every commit), `codeql` (Python,
  `security-extended`), and `dependency-review` (fail on high or worse).
- **Actions are pinned to a full commit SHA**, with the version in a comment.
  Jobs take the permissions they use and no more; checkouts keep no token.
- **Dependabot** opens weekly grouped updates for uv, GitHub Actions, and the
  lab's Docker files, with a seven-day cooldown (security updates skip it).
- **Concurrency:** a pull request's newer push cancels the older run; every
  commit of `main` keeps its own run (the group is the commit SHA).
- **SonarCloud** analysis layout lives in `.sonarcloud.properties`, for its
  automatic analysis. Its Quality Gate is not one of the required checks:
  Ruff, mypy, the test suite and CodeQL are the static bar.
- **Trivy** joins when the product ships a container image of its own. Lab
  images stay local and are not published.
- **Secret scanning and push protection** are on for the GitHub repository.
  Gitleaks still runs in CI over the whole history.
- **Dependabot alerts and security updates**, and private vulnerability
  reporting, are on for the repository.
- **Repository hygiene in tree:** `CODEOWNERS`, Contributor Covenant code of
  conduct, issue templates (bug / feature, blank issues off, security link),
  pull-request template, `.editorconfig`, and `OPEN_SOURCE_POLICY.md`.
  `make lint` also refuses unresolved conflict markers and forbidden
  credential paths in the tracked tree.
- **Nothing published describes how to exploit a finding.** Fix first; the
  public trail names the corrected behaviour.

## Consequences

- A ruleset on `main` requires these checks, with a pull request, a code
  owner's review, a branch up to date, squash merge only, signed commits,
  linear history, no force-push or deletion, and an empty bypass list. A
  second ruleset keeps a published `v*` tag from being moved or deleted.
- A medium CodeQL alert does not block the ruleset by default: correct it on
  `main` anyway; do not dismiss.
- CI publishes a demonstration dossier built from the lab's evidence
  (artifact `lab-demonstration-dossier`). It says nothing about any
  establishment ([ADR 18](0018-delivered-state-and-evidence-target.md)),
  and it does not replace CodeQL or dependency review.

Note, 2026-12-11: this record was written before the repository had a
remote, and said what would be set "once the remote exists". The repository
is now public on GitHub, and the text above was brought to the present: the
rulesets, the required checks, secret scanning and push protection,
Dependabot alerts and security updates, and private vulnerability reporting
are in place, as read on the repository on that date. Two things have not
changed: SonarCloud's Quality Gate is not a required check, and no workflow
builds or publishes a release, so none calls `eds gate --release`
([ADR 1](0001-compliance-as-code.md)).
