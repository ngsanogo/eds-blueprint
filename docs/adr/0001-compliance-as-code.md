# 1. Compliance as code

Status: accepted

## Context

The CNIL référentiel lets a hospital declare its warehouse conforming instead of asking for an authorisation, provided every point of a 116-row check-list holds. A platform that "aims at conformance" is worth little to a data-protection officer unless each point can be traced to what implements it and to a proof that can be run again. Roughly a third of the points are technical, a third need a person's validation on top of a mechanism, and a third are organisational: no software can establish them.

## Decision

The registry under `compliance/` is the product's backbone: one file per check-list point, naming the owning component, the automated tests that prove its technical part, and the evidence the hospital must add.

- A proof is one claim and one pytest test. Its scope is `product` (run on the code, in continuous integration) or `deployment` (run against an installed platform).
- A test run is recorded as an evidence file: outcomes only, dated, tied to a version and a revision.
- `eds gate` refuses a change when a named proof is not green, and a release while a technical or mixed point has a proof without a test.
- `eds audit` answers the check-list from evidence files and the site's declarations. A point is "Vrai" only when every proof passed and, where a person must validate, the site declared it. Anything unestablished is "À établir", never "Vrai".
- A technical point cannot be declared true by hand.

## Consequences

- A component is not done until its proofs are named in the registry and green.
- Renaming a test that the registry names breaks `eds registry check`: the link is deliberate.
- A hospital's dossier combines the product proofs of its release with deployment proofs run on its own installation; the lab's results never stand in for a site's.
- The dossier states what was proven and what the site declared. It is not a validation by a data-protection officer or a lawyer, and says so.
- Registry texts are in French, as paraphrases; the official wording stays the CNIL's.
