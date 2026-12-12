# 5. Structured data only in the first version

Status: accepted; the deposit format and its check exist ([ADR 20](0020-deposit-format.md)), the loading that will rest on them is planned

## Context

The référentiel adds obligations for some kinds of data: unstructured documents and free text must be de-identified in their content, metadata and file attributes before they enter the warehouse; genetic and location-tracking data need a dedicated key that only two profiles can use. Reliable de-identification of French clinical text is a research subject in itself, and a wrong guarantee there would be worse than none. The check-list accepts "N/A" for these points when such data is not collected.

## Decision

The first version takes structured data only. The deposit format will be a closed schema: a file with a field the data dictionary does not declare will be rejected whole. The dictionary will hold no free-text field, no document, no image, no genetic result and no location trace.

The points concerned (SEC-PSE-4, SEC-LOG-6.1, SEC-LOG-6.2) are marked not applicable by design in the registry, each naming the proof that the exclusion is enforced: "N/A" is to be a tested property of the platform, not a statement of intent.

Note, 2026-12-11: the two paragraphs above were in the present tense, as if the intake existed. It does not yet: the deposit format and the data dictionary are planned, and the proofs these three points name are not written. Until each of them has a test that passes, the tool answers these points "À établir", not "N/A": a point marked not applicable by design names at least one proof, and is "N/A" only while every one of them is green ([ADR 18](0018-delivered-state-and-evidence-target.md)). SEC-ALI-2, marked the same way because the platform offers no software for manual entry, follows the same rule.

Note, 2026-12-12: the deposit format, its dictionary and the check that refuses the rest now exist ([ADR 20](0020-deposit-format.md)), with the proofs these points named. Nothing loads a warehouse yet: each point also names the proof that only checked deposits are loaded, and stays "À établir" until it is written.

## Consequences

- A hospital that needs clinical notes, imaging, genetics or geolocation in its warehouse cannot use this version for them.
- Source values that are free text in the hospital's system must be mapped to coded concepts before deposit, or dropped.
- Lifting the exclusion later means a new decision record, the de-identification or dedicated-key mechanism, and proofs replacing the "N/A".
