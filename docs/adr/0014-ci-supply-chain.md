# 14. Continuous integration guards the supply chain

Status: accepted

## Context

The platform aims at hospital use under the CNIL référentiel. A change that
introduces a secret, a vulnerable dependency, or a weakened workflow must not
reach `main` unnoticed. The product already runs `make check`, Gitleaks,
actionlint and zizmor locally ([ADR 7](0007-software-supply.md) covers what
hosts install). GitHub Actions must say the same things once the repository
has a remote, without inventing a second bar.

## Decision

- **One aggregate check from CI.** The workflow exposes `ci-ok`, which passes
  only when every job of that workflow passed. A ruleset requires `ci-ok`, not
  each job by name, so adding a job never means editing the ruleset.
- **Required beside it, once the remote exists:** `commits` (Conventional
  Commits on the pull-request title and every commit), `codeql` (Python,
  `security-extended`), and `dependency-review` (fail on high or worse).
- **Actions are pinned to a full commit SHA**, with the version in a comment.
  Jobs take the permissions they use and no more; checkouts keep no token.
- **Dependabot** opens weekly grouped updates for uv, GitHub Actions, and the
  lab's Docker files, with a seven-day cooldown (security updates skip it).
- **Concurrency:** a pull request's newer push cancels the older run; every
  commit of `main` keeps its own run (the group is the commit SHA).
- **SonarCloud / SonarQube** analysis layout lives in `.sonarcloud.properties`.
  Connecting the cloud project and requiring its Quality Gate waits for the
  owner's word after the remote exists. Until then, Ruff, mypy, the test suite
  and CodeQL are the static bar.
- **Trivy** joins when the product ships a container image of its own. Lab
  images stay local and are not published.
- **Secret scanning and push protection** are enabled on the GitHub
  repository when available (GitHub Advanced Security on a private
  repository, or once the repository is public). Gitleaks still runs in CI
  over the history either way.
- **Repository hygiene in tree:** `CODEOWNERS`, Contributor Covenant code of
  conduct, issue templates (bug / feature, blank issues off, security link),
  pull-request template, `.editorconfig`, and `OPEN_SOURCE_POLICY.md`.
  `make lint` also refuses unresolved conflict markers and forbidden
  credential paths in the tracked tree.
- **Nothing published describes how to exploit a finding.** Fix first; the
  public trail names the corrected behaviour.

## Consequences

- Opening the remote includes turning these checks into a ruleset on `main`
  (squash only, signed commits, no force-push, empty bypass list).
- A medium CodeQL alert does not block the ruleset by default: correct it on
  `main` anyway; do not dismiss.
- The compliance dossier remains an artifact of CI; it does not replace CodeQL
  or dependency review.
