# 18. Delivered state and evidence target

Status: accepted; extends [ADR 1](0001-compliance-as-code.md)

## Context

The registry answered every point of the check-list in the present tense, whether the mechanism existed or was an intention. When this record was written, 57 of the 116 points named no test at all, and 9 more named a test for some of their proofs only: their files, and the dossier generated from them, read like those of the 9 points whose every proof has a test. Nothing in a point's file told a reader which of the three they were looking at.

Three more things let the tool say more than the repository proves:

- A point marked not applicable by design was answered "N/A" as soon as no proof had failed, even with its proof unwritten, or with no proof at all.
- An evidence run named its target with a free word, and its scope apart. A dossier built from the lab's evidence had the title and the answers of a site's dossier: "Vrai", for an installation of containers on one machine.
- The dossier spoke of conformity, and carried its reserve in some of its files only.

[ADR 1](0001-compliance-as-code.md) already said that anything unestablished is "À établir", and that the lab's results never stand in for a site's. Neither was held by the tool.

## Decision

**A point says what is delivered.** Each point carries a `state`, and the loader refuses a point whose state is not the one its proofs show:

| State       | The proofs show                    |
| ----------- | ---------------------------------- |
| `delivered` | Every proof names a test           |
| `partial`   | Some proofs name a test, some wait |
| `planned`   | No proof names a test              |
| `site`      | No proof: the establishment alone  |

The state could be computed and left out of the file. It is written, so that whoever reads one file sees it, and checked, so that it cannot drift.

**Three texts, by what they can claim.** `response` is the present tense: what the platform does today, each sentence resting on a proof that names a test; a planned point cannot have one. `planned` is the future tense: what is to be built; a delivered point cannot have one. `establishment` is what only the establishment can establish. The dossier writes each under its own heading, the planned one as « Réponse prévue — non livrée, non prouvée ». A planned or partial point is never "Vrai": a proof without a test leaves it "À établir".

**Not applicable, once proven.** A point marked `na_by_design` names at least one proof of the exclusion. It is "N/A" only while every one of those proofs is green; until then it is "À établir".

**Evidence says what it observed.** An evidence run carries a target, one of three: `code` (the product's code, in continuous integration), `lab` (the container lab) or `site` (an establishment's own installation). The scope of a run follows from its target. The file format changes with it (schema 2), and a file of the older format is refused rather than guessed at.

**The lab is a demonstration.** A dossier built with evidence from the lab is titled « Dossier de démonstration »; every file of it says that it describes the lab and no establishment; an answer that rests on a proof run on the lab is written "Vrai (lab)", "Faux (lab)" or "N/A (lab)". The tool refuses to read the lab's evidence together with a site's evidence or with a site's declarations: the two do not describe the same thing.

**The dossier reports; it does not pronounce.** Every generated file (the page, the Markdown files, the CSV, the JSON) carries the same notices: what the dossier is not, the project's independence from the CNIL and ANSSI, and the demonstration notice when it applies. The text says what the proofs and the declarations establish, never that a warehouse is conforming. `MANIFEST.sha256` is described as what it is: unsigned digests that reveal an accidental alteration.

**The figures are the registry's.** `eds registry stats` counts the points by state. The README publishes that table, and a test fails when the two differ.

## Consequences

- Writing the test of a planned proof changes its point's state: the same change moves what is now proven from `planned` to `response`, or `eds registry check` refuses the registry.
- The published figures show how much is planned: 57 points of 116 when this record was written. That is the point of them.
- Evidence files written before this decision are refused; the proofs are run again. Whoever reads `dossier.json` or `matrice.csv` adapts to their new fields (`schema_version` 2; the columns `livraison` and `reserve`).
- A site cannot reuse the lab's results. Its dossier needs the product proofs of the release it runs and the deployment proofs run on its own installation, with `--evidence-target=site`.
- In a demonstration dossier, a point that rests on product proofs alone keeps a plain "Vrai": those proofs ran on the code, which is the same for every installation of a release. The file's notices still say that the dossier is a demonstration.
- An evidence run is not signed, and neither is the dossier: the target is the word of whoever ran the proofs. Signing both is left to a later decision.
- The four points marked not applicable by design (SEC-ALI-2, SEC-LOG-6.1, SEC-LOG-6.2, SEC-PSE-4) are "À établir" until the intake that enforces their exclusion exists ([ADR 5](0005-structured-data-only.md)).
