# 5. Structured data only in the first version

Status: accepted

## Context

The référentiel adds obligations for some kinds of data: unstructured documents and free text must be de-identified in their content, metadata and file attributes before they enter the warehouse; genetic and location-tracking data need a dedicated key that only two profiles can use. Reliable de-identification of French clinical text is a research subject in itself, and a wrong guarantee there would be worse than none. The check-list accepts "N/A" for these points when such data is not collected.

## Decision

The first version takes structured data only. The deposit format is a closed schema: a file with a field the data dictionary does not declare is rejected whole. The dictionary holds no free-text field, no document, no image, no genetic result and no location trace.

The points concerned (SEC-PSE-4, SEC-LOG-6.1, SEC-LOG-6.2) are marked not applicable by design in the registry, each with a proof that the exclusion is enforced: "N/A" is a tested property of the platform, not a statement of intent.

## Consequences

- A hospital that needs clinical notes, imaging, genetics or geolocation in its warehouse cannot use this version for them.
- Source values that are free text in the hospital's system must be mapped to coded concepts before deposit, or dropped.
- Lifting the exclusion later means a new decision record, the de-identification or dedicated-key mechanism, and proofs replacing the "N/A".
