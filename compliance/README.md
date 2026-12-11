# Compliance registry

One file per point of a regulator's check-list. Today one check-list is covered: the CNIL référentiel on health-data warehouses (`cnil-eds/`, 116 points).

| Path                        | What                                                     |
| --------------------------- | -------------------------------------------------------- |
| `components.yaml`           | The components a point can be assigned to, with a phase  |
| `cnil-eds/framework.yaml`   | The check-list's identity and the order of its sections  |
| `cnil-eds/points/<id>.yaml` | One point: its criterion, its owner, its proofs          |

The texts rendered into the dossier (`title`, `criterion`, `response`, `claim`, `description`, `label`) are in French: the dossier is read by French data-protection officers and by the CNIL. Criteria are paraphrases; the official wording is the CNIL's, at the URLs in `framework.yaml`.

## A point

```yaml
id: SEC-RES-2
row: 54 # position in the check-list
section: 10.SEC-RES
title: Filtrage des flux
criterion: Émission et réception limitées aux machines identifiées et autorisées.
checklist_page: 14
allows_na: false # whether the check-list offers "N/A"
type: technical
component: network
phase: 1 # roadmap phase in which its proofs land
response: >-
  How the platform answers the point.
proofs:
  - id: undeclared-flow-dropped
    scope: deployment
    claim: Un flux absent de la matrice est rejeté entre deux hôtes de la plateforme.
    test: null # the pytest id of the test, once written
evidence:
  - kind: config-export
    description: Matrice de flux déployée
    export: flow-matrix # optional: the platform produces this piece itself
```

A piece with an `export` is attached to the dossier under `pieces/`: `flow-matrix` and `host-rulesets` when `eds audit` is given the site's inventory (`--inventory`), `tls-parameters` from the evidence run of the deployment proofs that observed the site.

`type` says who can establish the point:

| Type             | Established by                                              | Requires                             |
| ---------------- | ----------------------------------------------------------- | ------------------------------------ |
| `technical`      | The platform alone                                          | At least one proof                   |
| `mixed`          | The platform's proofs and a person's validation             | A proof and evidence from the site   |
| `organisational` | The hospital alone                                          | Evidence from the site               |

A proof is one claim and the test that establishes it. Its `scope` says what the test runs against:

- `product`: the code of a release, in continuous integration;
- `deployment`: an installed platform, the lab or a hospital's.

A hospital's dossier needs both: the product proofs of the release it runs, and the deployment proofs run on its own installation. The same proof `id` in several points is the same proof.

`na_by_design` marks a point that the product's scope makes not applicable (this version takes no genetic data, for instance). It only holds while the proofs of that exclusion pass.

## Answers

The check-list knows three answers. The dossier adds a fourth, so that an incomplete dossier is never read as a conforming one.

| Answer    | When                                                                                   |
| --------- | -------------------------------------------------------------------------------------- |
| Vrai      | Every proof passed and, for a mixed or organisational point, the site declared it true |
| Faux      | A proof failed, or the site declared the point false                                   |
| N/A       | The site declared it not applicable, or the product excludes it by design              |
| À établir | Anything else: a proof not written, not run, or a declaration missing                  |

## Commands

```bash
uv run eds registry check   # schema, cross-references, and the tests the registry names
uv run eds registry stats   # points by type and phase, proof coverage
uv run eds gate --evidence build/evidence/product.json            # every named proof is green
uv run eds gate --evidence … --release                            # and no technical point lacks a test
uv run eds audit --evidence … --site site.yaml --out build/dossier
```

Evidence files are written by the test run: `pytest --evidence-out=FILE [--evidence-scope=deployment --evidence-target=NAME]`. Deployment proofs live in `tests/deployment/` and observe an installed site through its Ansible inventory: `pytest tests/deployment --inventory DIR --root FILE`, from an administrator's workstation that holds the site's root certificate, as `make lab-prove` does for the lab (which also passes `--via`, since the lab publishes its services on local ports). The inventory names the machine that keeps the site's directory (`keeps_the_directory`): the proofs make made-up people there, and remove them.

## The site file

What only the hospital can state, by a named person:

```yaml
name: Centre hospitalier d'exemple
declarations:
  "3.2.1":
    answer: vrai # vrai | faux | n/a
    attested_by: Déléguée à la protection des données
    attested_on: 2026-11-30
    documents: [pieces/decision-gouvernance.pdf]
  "11.4":
    answer: n/a
    justification: Aucun prestataire n'héberge les données.
```

A technical point cannot be declared true: only its proofs establish it. A declaration is the site's word, recorded and dated; the dossier presents it as such.
