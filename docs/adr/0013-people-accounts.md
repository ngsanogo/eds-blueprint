# 13. People's accounts: who creates them, what they may hold, and how passwords age

Status: accepted; narrowed by [ADR 17](0017-establishment-directory.md) (its password rules apply to the platform's own accounts)

## Context

The identity provider ([ADR 12](0012-identity-provider.md)) opens a session with a password and a second factor, and each entitlement profile ([ADR 11](0011-entitlement-profiles.md)) is a group of its realm. Nobody but deployment could create an account. As the project reads the CNIL's recommendation (deliberation no. 2022-100 of 21 July 2022), it also asks that commonly used passwords be refused and that administration passwords be renewed on a schedule; those two rules were named without a proof.

## Decision

- **A seventh entitlement profile, `identity-manager`.** It opens no patient data, uses the `services` zone, and is validated by the governance. Its holders create and close people's accounts and assign a profile. Deployment gives that group the realm-management roles that do so (`manage-users`, which includes assigning groups, plus `view-users`, `query-users`, `query-groups`, `view-realm`).
- **A temporary password at creation.** An account made for a person starts with a password marked temporary; the provider asks for a new one before a session opens. How that first password reaches its holder is still the site's procedure. People of the hospital's directory have no such password: theirs is the directory's ([ADR 17](0017-establishment-directory.md)).
- **No account mixes identities and research data.** The product refuses any set of groups that would open identifying data with pseudonymised or aggregated data. Deployment proves that no live account holds both; someone who needs both holds two accounts, as ADR 12 already chose.
- **Commonly used passwords are refused from a list the product ships.** The file (`src/eds/identity/eds-blueprint.txt`) is a list of fifteen entries written for the project, not taken from a third-party corpus; it is installed under the provider's password-blacklists directory, and named in the realm's password policy. A site may extend the file the provider reads; the product's entries stay the baseline every release proves against. Note, 2026-12-11: the list's size was not stated. Fifteen entries show that the mechanism refuses a listed password; they are not a survey of the passwords people commonly use, and a site that relies on this rule extends the file.
- **Administration passwords renew after one year.** The profiles `administrator` and `identity-manager` are privileged. A daily timer on the provider's host signs a request as deployment does and adds `UPDATE_PASSWORD` when a privileged person's password is at least a year old. Nobody else is made to change on a schedule.

## Consequences

- The closed list of profiles gains one entry. Sites that already deployed need a new run to create the group and its roles.
- Identity managers reach the provider's administration for their realm. Closing the administration paths to workstations still waits for a filter in front of the provider (ADR 12).
- SEC-AUT-1.2 gains two deployment proofs, of the list and of the renewal. SEC-HAB-2 gains a proof that no account mixes levels; the proof that deployed rights follow profiles still waits for a door that enforces a profile. Note, 2026-12-11: this consequence said that SEC-AUT-1.2 "can be answered once" those proofs are green. They show what the platform's own accounts refuse and renew, on the installation where they run; the point has been a mixed one since [ADR 17](0017-establishment-directory.md), and the rest is the establishment's to attest.
- The hospital's directory became the source of people's accounts with [ADR 17](0017-establishment-directory.md). Named managers make by hand only the platform's own accounts; the rules above apply to those, not to passwords the directory holds.
- The renewal tool uses the deployment key on the provider's host, as the authority's password already does: root on that host can renew anyone. That host is reached through the bastion only.
- A site that wants a different renewal period, or a longer common-passwords list, changes inventory defaults or extends the file; the product's figures stay what the proofs check.
