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

`make help` lists the other targets; `make scale` times the warehouse on as many made-up patients as you ask, for a change to how it loads, reads or erases. `make check` needs Docker with Compose,
for the PostgreSQL server its tests start and destroy, and for the Debian
image it tries the hosts' code in; `make lab` needs it
too, and about three minutes once the images exist.

## Rules that do not bend

- **No real data.** No patient data, no real hospital, clinician or patient name, no production address: not in code, tests, fixtures, logs, screenshots or documentation. Use synthetic data and reserved names (`example.org`, `*.example`, `*.test`).
- **No secret in the repository.** Missing configuration or a missing secret must stop a service from starting; a default credential is a bug. `make lint` refuses tracked credential paths and unresolved conflict markers.
- **Open source only.** Every dependency, and every component the roles install, is under an OSI-approved licence ([`OPEN_SOURCE_POLICY.md`](OPEN_SOURCE_POLICY.md)).
- **No claim of conformity.** The software proves what is technical. It never presents a point as validated by a data-protection officer, a clinician or a lawyer, and it never pronounces a warehouse conforming. In the registry, a point's `response` holds only what the platform does today; what is not built yet goes in `planned`, in the future tense, what only the establishment can establish goes in `establishment`, and the loader checks the point's `state` against its proofs ([ADR 18](docs/adr/0018-delivered-state-and-evidence-target.md)). The lab is not a site: a dossier built from the lab's evidence is a demonstration and says so, and only the proofs an establishment runs on its own installation say anything about that installation.
- **Never weaken a check to get a change in**: not a test, a lint rule, a workflow or a compliance proof.
- **Conduct.** [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## Changing the code

- Everything in the repository is in English, except the registry texts that are rendered into the dossier, which are in French (see [`compliance/README.md`](compliance/README.md)).
- A behaviour comes with its test. A behaviour that answers a check-list point comes with its proof: name the test in the point's file under `compliance/`.
- A change to a contract of the system (data model, security strategy, zone topology) comes with a decision record under [`docs/adr/`](docs/adr/), and with what it changes of [the page that says how the platform is built](docs/architecture.md). A decision that stops holding is superseded by a new one.
- Documentation uses the present tense for what the tree holds and tests prove, and the future tense for what is planned. A decision record is not rewritten: what has changed since is on the page above, and a new one supersedes it.
- A new runtime dependency needs a reason the standard library cannot meet ([decision 4](docs/adr/0004-python.md)).

## Commits

[Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/).
Types in use: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`,
`build`, `ci`, `chore`, `revert`. Header ≤ 93 characters (squash-merge adds
the pull-request number), imperative, no final period.
`scripts/validate-conventional-commit.sh` is what CI runs on the title and on
every commit of a pull request, a bot's commits aside.

## On GitHub

The repository's ruleset protects `main`: pull request, squash merge only,
signed commits, linear history, a branch up to date with `main`, no
force-push or deletion, empty bypass list, and these checks (job names as
GitHub reports them):

| Check | What it proves |
| --- | --- |
| `ci-ok` | Every job of `CI` passed (`check`, `lab`, `audit`) |
| `commits` | Title and commits follow Conventional Commits |
| `codeql` | CodeQL Python `security-extended` found nothing that fails the gate |
| `dependency-review` | New or upgraded dependencies introduce no high-or-worse advisory |

A job added to CI joins `ci-ok`, not the ruleset. Workflows pin each action to
a full commit SHA. Dependabot opens weekly updates for uv, Actions and the
lab's and the tests' Docker files ([ADR 14](docs/adr/0014-ci-supply-chain.md)).

Secret scanning and push protection are on for the repository, and Gitleaks
still runs in `CI` over the whole history (`make secrets`). Dependabot alerts
and security updates are on, and so is private vulnerability reporting. The
ruleset asks a code owner's review on every change
([`.github/CODEOWNERS`](.github/CODEOWNERS)). A second ruleset keeps a
published `v*` tag from being moved or deleted.

`.sonarcloud.properties` holds the layout for SonarCloud's automatic
analysis; the checks `main` requires are the four above. Its quality gate
lets some issues through: correct [those a pull request
opens](https://sonarcloud.io/project/pull_requests_list?id=ngsanogo_eds-blueprint)
before it is merged. What is noise carries `NOSONAR` and the reason, on its
line. Trivy will join when the product ships a published image.

### Private vulnerability fixes

A fault of a published version that someone could exploit stays private until
the fixed version is ready: local branch, private draft advisory, then open
the pull request, merge once green, publish the version, and only then the
advisory. See [`SECURITY.md`](SECURITY.md).

## Reporting a vulnerability

See [`SECURITY.md`](SECURITY.md).
