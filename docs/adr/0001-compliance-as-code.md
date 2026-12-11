# 1. Compliance as code

Status: accepted; extended by [ADR 18](0018-delivered-state-and-evidence-target.md)

## Context

The CNIL adopted a référentiel for health-data warehouses (deliberation no. 2021-118 of 7 October 2021) and published a conformity check-list for it on 28 September 2022. What that framework requires, of whom and with what effect is said by the CNIL's own texts, which alone are authoritative ([`compliance/README.md`](../../compliance/README.md) names them); this project works from the check-list, of which the registry holds 116 points. A platform that "aims at conformance" is worth little to a data-protection officer unless each point can be traced to what implements it and to a proof that can be run again. In the project's own classification, roughly a third of the points are technical, a third need a person's validation on top of a mechanism, and a third are organisational: no software can establish them.

Note, 2026-12-11: the first sentence of this context used to restate the legal regime in the project's words. It now refers to the CNIL's texts.

## Decision

The registry under `compliance/` is the product's backbone: one file per check-list point, naming the owning component, the automated tests that prove its technical part, and the evidence the hospital must add.

Note, 2026-12-11: since [ADR 18](0018-delivered-state-and-evidence-target.md), each point also carries a `state` (delivered, partial, planned, or the site's to establish), which the loader checks against the point's proofs. What the platform does today, what is planned and what only the establishment can establish are three separate texts, and a planned or partial point is never "Vrai".

- A proof is one claim and one pytest test. Its scope is `product` (run on the code, in continuous integration) or `deployment` (run against an installed platform).
- A test run is recorded as an evidence file: outcomes only, dated, tied to a version and a revision.
- `eds gate` refuses a change when a named proof is not green, and a release while a technical or mixed point has a proof without a test. Note, 2026-12-11: `eds gate --release` exists, but no workflow and no Makefile target calls it yet. Version 0.1.0 is a first development snapshot, tagged without passing it: most technical and mixed points still have a proof without a test.
- `eds audit` answers the check-list from evidence files and the site's declarations. A point is "Vrai" only when every proof passed and, where a person must validate, the site declared it. Anything unestablished is "À établir", never "Vrai".
- A technical point cannot be declared true by hand.

## Consequences

- A component is not done until its proofs are named in the registry and green.
- Renaming a test that the registry names breaks `eds registry check`: the link is deliberate.
- A hospital's dossier combines the product proofs of its release with deployment proofs run on its own installation; the lab's results never stand in for a site's. Note, 2026-12-11: [ADR 18](0018-delivered-state-and-evidence-target.md) makes the tool hold to this. Each evidence run carries a typed target (`code`, `lab` or `site`); a dossier built from the lab's evidence is a demonstration, shows an answer that rests on a proof run on the lab as "Vrai (lab)", and cannot be combined with a site's declarations or a site's evidence.
- The dossier states what was proven and what the site declared. It is not a validation by a data-protection officer or a lawyer, and says so.
- Registry texts are in French, as paraphrases; the official wording stays the CNIL's.
