# Contributing

Accepted contributions are published under the [MIT License](LICENSE). By
opening a pull request you agree that your contribution may be distributed
under that license. This project does not ask contributors to assign copyright.

## Setup

Install [mise](https://mise.jdx.dev), then from the repository root:

```bash
mise install   # uv and the linters, at the versions pinned in mise.toml
uv sync        # Python and the dependencies, at the versions locked in uv.lock
make check     # what continuous integration runs first
```

`make help` lists the other targets. `make lab` needs Docker and about three
minutes once the images exist.

## Rules that do not bend

- **No real data.** No patient data, no real hospital, clinician or patient name, no production address: not in code, tests, fixtures, logs, screenshots or documentation. Use synthetic data and reserved names (`example.org`, `*.example`, `*.test`).
- **No secret in the repository.** Missing configuration or a missing secret must stop a service from starting; a default credential is a bug. `make lint` refuses tracked credential paths and unresolved conflict markers.
- **Open source only.** Every dependency and recommended server is OSI-approved and compatible with MIT ([`OPEN_SOURCE_POLICY.md`](OPEN_SOURCE_POLICY.md)).
- **No claim of conformity.** The software proves what is technical. It never presents a point as validated by a data-protection officer, a clinician or a lawyer.
- **Never weaken a check to get a change in**: not a test, a lint rule, a workflow or a compliance proof.
- **Conduct.** [`CODE_OF_CONDUCT.md`](.github/CODE_OF_CONDUCT.md).

## Changing the code

- Everything in the repository is in English, except the registry texts that are rendered into the dossier, which are in French (see [`compliance/README.md`](compliance/README.md)).
- A behaviour comes with its test. A behaviour that answers a check-list point comes with its proof: name the test in the point's file under `compliance/`.
- A change to a contract of the system (data model, security strategy, zone topology) comes with a decision record under [`docs/adr/`](docs/adr/).
- A new runtime dependency needs a reason the standard library cannot meet ([decision 4](docs/adr/0004-python.md)).

## Commits

[Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/).
Types in use: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`,
`build`, `ci`, `chore`, `revert`. Header ≤ 93 characters (squash-merge adds
the pull-request number), imperative, no final period, **no trailer** of any
kind. `scripts/validate-conventional-commit.sh` is what CI runs on the title
and on every commit of a pull request.

## On GitHub

Once the repository has a remote, its rulesets protect `main`: pull request,
squash merge only, signed commits, no force-push or deletion, empty bypass
list, and these checks (job names as GitHub reports them):

| Check | What it proves |
| --- | --- |
| `ci-ok` | Every job of `CI` passed (`check`, `lab`, `audit`) |
| `commits` | Title and commits follow Conventional Commits |
| `codeql` | CodeQL Python `security-extended` found nothing that fails the gate |
| `dependency-review` | New or upgraded dependencies introduce no high-or-worse advisory |

A job added to CI joins `ci-ok`, not the ruleset. Workflows pin each action to
a full commit SHA. Dependabot opens weekly updates for uv, Actions and the
lab's Docker files ([ADR 14](docs/adr/0014-ci-supply-chain.md)).

Secret scanning and push protection belong on the repository settings when
available (on a private repository they need GitHub Advanced Security; they
are free once the repository is public). Gitleaks still runs in `CI` over the
whole history (`make secrets`). Enable Dependabot alerts on the repository
settings as soon as the remote exists. CODEOWNERS reviews every change.

SonarCloud's layout is prepared in `.sonarcloud.properties`. Connecting the
project and requiring its Quality Gate waits for an explicit decision after
the remote exists. Trivy joins when the product ships a published image.

### Private vulnerability fixes

A fault of a published version that someone could exploit stays private until
the fixed version is ready: local branch, private draft advisory, then open
the pull request, merge once green, publish the version, and only then the
advisory. See [`SECURITY.md`](SECURITY.md).

## Reporting a vulnerability

See [`SECURITY.md`](SECURITY.md).
