# 11. People are let in through a closed list of entitlement profiles

Status: accepted; extended by [ADR 13](0013-people-accounts.md) (a seventh profile)

## Context

The référentiel wants access given through entitlement profiles, as needed and exclusively, with a granularity per profile, and never one profile that reaches identities and pseudonymised data together. It also tells apart who may receive what: a research team, for an approved project; the establishment's own staff, for their missions; a small team for re-identification; those who administer systems, validated by their line manager rather than by the governance.

The platform had zones and flows, and no statement of who a person may be in it. The identity provider, the bastion, the databases' roles and the portal each need that answer, and it has to be the same one.

## Decision

- **One list of profiles, shipped with the product** (`src/eds/entitlements/profiles.yaml`). It is closed: a profile is added by a reviewed change to the product, not by a site's setting.
- **A profile states what it opens.** Its perimeter in a sentence; the zones whose services its holder uses; the levels of patient data it opens (aggregated, pseudonymised, identifying), always stated, and empty when it opens none; whether it is given for one project; who validates an entitlement to it.
- **The model holds these rules, whatever the list becomes:**
  - identifying data is opened alone, never with another level;
  - it is opened through the zones that hold identities (`intake`, `nominative`), and a profile that enters one of them enters nothing else;
  - a workspace is opened by a profile given per project, and such a profile never opens the warehouse as well ([ADR 2](0002-seven-zones.md));
  - a line manager validates only a profile that opens no patient data.
- **Six profiles to begin with:**

| Profile             | Zone         | Patient data              | Per project | Validated by |
| ------------------- | ------------ | ------------------------- | ----------- | ------------ |
| `administrator`     | `admin`      | none                      | no          | line manager |
| `trace-reviewer`    | `services`   | none                      | no          | governance   |
| `warehouse-steward` | `warehouse`  | aggregated, pseudonymised | no          | governance   |
| `reidentification`  | `nominative` | identifying               | no          | governance   |
| `project-member`    | `workspaces` | aggregated, pseudonymised | yes         | governance   |
| `export-verifier`   | `airlock`    | aggregated, pseudonymised | no          | governance   |

- **The dossier carries the list.** `eds audit` attaches it to the points it answers, and `eds entitlements profiles` prints it.

## Consequences

- Every component that lets a person in takes its rights from this list: the identity provider's groups, the bastion's accounts, the databases' roles, the portal. Nothing enforces a profile yet; each of them brings the deployment proof that it does, beginning with an authenticated account that has no profile and reaches nothing. Note, 2026-12-11: the list has seven profiles since [ADR 13](0013-people-accounts.md) added `identity-manager`. Two profiles open something today: the authority signs an administrator's SSH certificate only for a holder of `administrator` ([ADR 15](0015-administrators-access.md)), and the provider gives its account-management roles to the `identity-manager` group ([ADR 13](0013-people-accounts.md)). No door to patient data exists yet, so nothing enforces the five profiles that open some. Note, 2026-12-12: the first one exists. The door of the restricted team opens to holders of `reidentification` alone, and stands in the intake zone, which that profile now opens instead of `nominative` ([ADR 30](0030-reidentification-door.md)).
- A site cannot make a profile of its own. What an auditor reads in one dossier holds for every installation of the same release; a hospital whose organisation does not fit asks for a change to the product.
- The administrator's profile opens no patient data. That says what an administrator is entitled to, not what the root account of a host can technically read: the bastion, its recorded sessions and the restricted team answer for that gap.
- The list names profiles, not people. An entitlement (a person, a profile, a project where the profile wants one, a validation, an end date) belongs to the entitlement register, which comes with the portal.
- A profile that opens patient data and is not given per project is for the establishment's own staff; someone from outside is let in as a member of a project. The entitlement register will hold to that when it records who a holder is.
- Someone who needs both identities and pseudonymised data cannot get them from one profile. Whether they then hold two accounts, or one account that takes one profile at login, is decided with the identity provider: the référentiel allows either.
- Profiles for reading indicators and for the members of the governance come with the components they use.
