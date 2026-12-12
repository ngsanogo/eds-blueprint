# Compliance registry

One file per point of a regulator's check-list. Today one check-list is covered: the CNIL's check-list for its référentiel on health-data warehouses (`cnil-eds/`, 116 points).

| Path                        | What                                                                 |
| --------------------------- | -------------------------------------------------------------------- |
| `components.yaml`           | The components a point can be assigned to, with a phase              |
| `cnil-eds/framework.yaml`   | The check-list's identity, its source and the order of its sections  |
| `cnil-eds/points/<id>.yaml` | One point: its criterion, its owner, its state, its proofs           |

## The source, and whose text it is

- **The référentiel.** CNIL, « Référentiel relatif aux traitements de données à caractère personnel mis en œuvre à des fins de création d'entrepôts de données dans le domaine de la santé », adopted by its délibération n° 2021-118 du 7 octobre 2021: [the deliberation on Légifrance](https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000044239566), [the text on cnil.fr](https://www.cnil.fr/sites/default/files/atoms/files/referentiel_entrepot.pdf).
- **The check-list.** The « check-list de conformité » the CNIL published for that référentiel on 28 September 2022: [its announcement](https://www.cnil.fr/fr/entrepots-de-donnees-de-sante-la-cnil-publie-une-check-list-de-conformite-son-referentiel), [the document](https://www.cnil.fr/sites/default/files/atoms/files/check-list_de_conformite_referentiel-donnes-sante.pdf). The registry was written from the check-list as read on 9 December 2026; `framework.yaml` holds these references and that date.
- **Whose text.** Both are the CNIL's, and their official wording prevails. The registry does not reproduce them: each `criterion` is the project's own short restatement, there to find the official entry (`checklist_page`), never to replace it. Whoever answers the check-list reads it at the CNIL's addresses. What answering it means for a data controller is set out in the CNIL's own texts; the registry does not restate the law.
- **Reuse.** cnil.fr states, in its [mentions légales](https://www.cnil.fr/fr/mentions-legales), that unless stated otherwise its texts may be reused under the Creative Commons Attribution-NoDerivatives 4.0 licence (CC BY-ND 4.0): the source is named and the text is not modified. This repository holds no copy of them.
- **Independence.** EDS Blueprint is neither issued, reviewed nor endorsed by the CNIL, by ANSSI or by any other public body. The types the registry gives the points (`technical`, `mixed`, `organisational`) are the project's reading, not the CNIL's.

The texts rendered into the dossier (`title`, `criterion`, `response`, `planned`, `establishment`, `na_by_design`, `claim`, `description`, `label`) are in French: the dossier is meant for the data-protection officer and the teams of a French establishment.

## A point

```yaml
id: SEC-LOG-2
row: 57 # position in the check-list
section: 10.SEC-LOG
title: Chiffrement au repos et gestion des clés
criterion: Données chiffrées au repos (RGS B1) avec procédure opérationnelle de gestion des clés.
checklist_page: 14
allows_na: false # whether the check-list offers "N/A"
type: mixed
component: storage-encryption
phase: 1 # roadmap phase in which its proofs land
state: partial # what is delivered today: checked against the proofs
response: >-
  What the platform does today, in the present tense. Every sentence rests on a proof that names a test.
planned: >-
  What the platform is meant to do, in the future tense. Not delivered, not proven.
establishment: >-
  What only the establishment can establish.
proofs:
  - id: secrets-store-opened-by-shares
    scope: deployment
    claim: Le coffre à secrets ne s'ouvre qu'avec plusieurs parts de sa clé.
    test: tests/deployment/test_secrets.py::test_the_secrets_store_opens_only_with_the_administrators_shares
  - id: data-volumes-encrypted
    scope: deployment
    claim: Chaque volume de données est chiffré.
    test: null # the pytest id of the test, once written
evidence:
  - kind: generated-report
    description: Procédure de gestion des clés
  - kind: site-attestation
    description: Validation de la procédure et désignation des détenteurs de clés
```

A piece of evidence may name an `export`, which the platform produces itself. It is attached to the dossier under `pieces/`: `flow-matrix` and `host-rulesets` when `eds audit` is given the site's inventory (`--inventory`), `tls-parameters` from the evidence run of the deployment proofs that observed the site.

## What is delivered, and what is planned

The registry must never say, in the present tense, something the repository does not do and prove. `state` says what a reader is looking at, and the loader refuses a point whose state is not the one its proofs show:

| State       | The proofs show                         | `response`       | `planned`        |
| ----------- | --------------------------------------- | ---------------- | ---------------- |
| `delivered` | Every proof names a test                | Required         | Refused          |
| `partial`   | Some proofs name a test, some wait      | Required         | Required         |
| `planned`   | No proof names a test                   | Refused          | Required         |
| `site`      | No proof: the establishment alone       | Refused          | Optional         |

- `response` is the present tense: only what a named test proves. `planned` is the future tense: the dossier writes it under « Réponse prévue — non livrée, non prouvée ». `establishment` says what only the establishment can establish; an organisational point must have one, a technical point cannot.
- A point with a proof still to write is never answered "Vrai": its answer is "À établir" until every proof has its test and that test passes.
- "Delivered" says that the tests exist. Whether a site passes them is what its own evidence says.
- `uv run eds registry stats` counts the points by state; the README publishes those figures and a test keeps them equal.

`type` says who can establish the point:

| Type             | Established by                                              | Requires                             |
| ---------------- | ----------------------------------------------------------- | ------------------------------------ |
| `technical`      | The platform alone                                          | At least one proof                   |
| `mixed`          | The platform's proofs and a person's validation             | A proof and evidence from the site   |
| `organisational` | The hospital alone                                          | Evidence from the site               |

A proof is one claim and the test that establishes it. Its `scope` says what the test runs against:

- `product`: the code of a release, in continuous integration;
- `deployment`: an installed platform.

The same proof `id` in several points is the same proof.

`na_by_design` marks a point that the product's scope makes not applicable (this version is meant to take no genetic data, for instance). It must name at least one proof of that exclusion, and it holds only while every one of those proofs is green: until then the point is "À établir", like any other.

## Evidence: the code, the lab, a site

An evidence run records which tests passed and what they observed (`--evidence-target`):

| Target | Observed                                | Establishes                                    |
| ------ | --------------------------------------- | ---------------------------------------------- |
| `code` | The product's code, in CI (the default) | `product` proofs, for every site of a release  |
| `lab`  | The container lab                       | `deployment` proofs, for the lab only          |
| `site` | An establishment's own installation     | `deployment` proofs, for that establishment    |

The lab's results never stand in for a site's ([ADR 1](../docs/adr/0001-compliance-as-code.md), [ADR 18](../docs/adr/0018-delivered-state-and-evidence-target.md)). So:

- a dossier built with evidence from the lab is a demonstration: it is titled « Dossier de démonstration », every file of it says that it describes the lab and no establishment, and an answer that rests on a proof run on the lab is written "Vrai (lab)", "Faux (lab)" or "N/A (lab)", never as a site's;
- `eds audit` and `eds gate` refuse to read the lab's evidence together with a site's, and `eds audit` refuses it together with a site's declarations;
- a hospital's dossier needs the product proofs of the release it runs and the deployment proofs run on its own installation.

An evidence run is not signed: it is the word of whoever ran the proofs, and the dossier says so.

## Answers

The check-list knows three answers. The dossier adds a fourth, so that an incomplete dossier is never read as a complete one. An answer reports what the proofs and the site's declarations establish. It is never a statement of conformity: only the data controller makes one.

| Answer    | When                                                                                             |
| --------- | ------------------------------------------------------------------------------------------------ |
| Vrai      | Every proof passed and, for a mixed or organisational point, the site declared it true           |
| Faux      | A proof failed, or the site declared the point false                                             |
| N/A       | The site declared it not applicable, or every proof of an exclusion by design passed             |
| À établir | Anything else: a proof not written, not run or skipped, or a declaration missing                 |

## The dossier

`eds audit` writes `index.html` (the whole dossier as one page), `index.md`, `matrice.md`, `matrice.csv`, `ecarts.md`, `fiches.md`, `dossier.json`, the evidence runs under `preuves/`, the attached pieces under `pieces/`, and `MANIFEST.sha256`.

- Every one of these documents carries the same notices, because any of them can be read alone: what the dossier is not (a validation by a data-protection officer, legal advice, a declaration of conformity), that the project is independent of the CNIL and ANSSI, and, when it applies, that the dossier is a demonstration on the lab. In `matrice.csv` they travel in a `reserve` column on every row; in `dossier.json`, in a `notices` object.
- `MANIFEST.sha256` lists the SHA-256 digest of each file. It reveals an accidental alteration and nothing more: it is not signed, and it is computed again with every dossier.

## Commands

```bash
uv run eds registry check   # schema, cross-references, and the tests the registry names
uv run eds registry stats   # points by type, by state and by phase; proof coverage
uv run eds registry stats --markdown                              # the table the README publishes
uv run eds gate --evidence build/evidence/product.json            # every named proof is green
uv run eds gate --evidence … --release                            # and no technical or mixed point lacks a test
uv run eds audit --evidence … --site site.yaml --out build/dossier
```

`eds gate --release` exists and is tested, but no workflow or `make` target calls it yet: it would refuse today's tree, whose planned points have no test.

Evidence files are written by the test run: `pytest --evidence-out=FILE [--evidence-target=lab|site]`. Deployment proofs live in `tests/deployment/` and observe an installed site through its Ansible inventory: `pytest tests/deployment --inventory DIR --root FILE --evidence-target=site`, from an administrator's workstation that holds the site's root certificate, as `make lab-prove` does for the lab with `--evidence-target=lab` (it also passes `--via`, since the lab publishes its services on local ports).

These proofs act on what they observe. The inventory names the machine that keeps the site's directory (`keeps_the_directory`): the proofs make made-up people there and at the identity provider, and remove them; they close a trial account with wrong passwords, probe every host's ports and TLS suites, and run one more backup of each host. Where the inventory says that a machine gets a made-up officer's mail (`receives_the_officers_mail`, the folder it is kept in), they also record a medical emergency about nobody real and read the message it sends: set it on the lab alone, for a site's real officer would be written to. Without it, that proof is skipped. Run them only on an installation you answer for, with the agreement of whoever owns the directory.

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
