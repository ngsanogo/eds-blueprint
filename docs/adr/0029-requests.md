# 29. An identity is looked up for a request that one person records and another accepts

Status: accepted; replaces the way [ADR 21](0021-pseudonyms.md) had identities looked up

## Context

The référentiel has identities looked up for a few purposes (5.5), by a small team (SEC-REI-4), in three procedures: someone exercises their rights, patients are contacted again for a study, a medical emergency (SEC-REI-1 to 3). It asks for what it takes to have them used only when a person concerned or a health professional really asked (SEC-REI-5).

The database of the nominative zone had one function that answered to a purpose and a reference. Both were written down, and neither was checked by anyone: whoever could call it could name any request, and look up whom they liked.

## Decision

**A request is recorded first**: the purpose, the reference the hospital files it under (a letter, a protocol), and the people it is about. Looking them up takes the number of that request and nothing else. Nobody can be added to it.

**A second person accepts it, or refuses it.** They see what the first one recorded, the people included, and compare it with what the hospital received. Nobody decides on a request of their own. What was decided stays so.

**Only who recorded a request opens it, for a week.** Each time is written in a register, and in the server's log, which nobody there can undo. A request nobody decides lapses after a month.

**A purpose goes one way.** Someone who exercises their rights is named by the number the hospital knows them by, and what is learnt is their pseudonym, with the identity on file to check that it is them. Every other purpose starts from a pseudonym. Had a purpose served to go both ways, the exercise of rights would name whoever is behind a pseudonym.

**An emergency needs the second person too.** Whoever treats someone has their identity in the patient record; what starts from a pseudonym is found in the warehouse, by people who work on it, and leaves the time to call a colleague. A way round for emergencies would be the way round.

**The database holds these rules**, like the others of that zone. The service that will speak to it for the team is told by the identity provider who its user is, and tells the database: the rules do not depend on its screens. The account it signs in as has no right on the table, and changes no request but by these functions.

**Whom a request names is forgotten once it is closed**, the same night. Numbers are sealed while they are kept, as in the rest of the table, and the keys' renewal ([ADR 28](0028-renewed-keys.md)) seals them again. The request stays, with how many people it named.

## What was not chosen

- **Recording who asked, and deciding nothing beforehand.** A register read afterwards finds an abuse once the identity is known.
- **The database telling, when a request is recorded, whether it knows those people**: that alone says someone was a patient, before anyone accepted the request.
- **Letting the site set the week, the month, or who may decide alone.** An auditor reads one rule, the same everywhere.

## Consequences

- A team of one can look nobody up. A hospital needs two people at least, and two it can reach for emergencies.
- The database believes the service on who its user is. Whoever holds that service's account and the keys can pass for two people; the server's log still says what they did.
- The same person with two accounts at the identity provider is two people here. The register of entitlements has to see to it.
- Nobody signs in to that account on a site yet, and no screen records a request: this is the rule the door will open on. Note, 2026-12-12: that door exists ([ADR 30](0030-reidentification-door.md)), and the warehouse answers people who exercise their rights ([ADR 31](0031-rights.md)). The data-protection officer is told of each medical emergency since [ADR 33](0033-emergency-alert.md).
