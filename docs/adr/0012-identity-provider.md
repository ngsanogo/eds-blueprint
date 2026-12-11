# 12. People sign in at one identity provider, with a password and a second factor

Status: accepted

## Context

The référentiel asks that any access to personal data go through strong authentication, two factors at least, for people inside the establishment and outside it, and that a password, where one is a factor, follow the CNIL's recommendation in force (deliberation 2022-100 of 21 July 2022). The platform will have several doors: the bastion, the workspaces, the portal, the indicators. A door that kept accounts of its own would keep a password policy of its own, and an auditor would have as many policies to check as there are doors. The entitlement profiles ([ADR 11](0011-entitlement-profiles.md)) also need accounts to be given to.

## Decision

- **One identity provider, on the `services` host.** It is Keycloak, taken from the software lock ([ADR 7](0007-software-supply.md)): its publisher makes no Debian package, so the checked archive is unpacked in a directory that root owns, with the version it holds written beside it. It runs on the Java machine and the PostgreSQL server that Debian packages. It speaks OpenID Connect and SAML to the doors, and takes people's accounts from the establishment's directory ([ADR 17](0017-establishment-directory.md)).
- **One realm, defined by the product.** `eds identity realm` prints it; deployment creates it and brings its settings back to that definition at every run. Nobody registers, recovers a password or stays signed in on their own. The realm the provider is administered through holds no person.
- **A session takes a password and a code.** The code comes from an authenticator application (TOTP). Both steps are required of everyone, with no condition: someone who has no second factor yet is made to add one before anything opens. A client that hands over a person's password gets no token, with a code or without one.
- **Passwords follow the recommendation as if the password were alone**, though it never is: fourteen characters at least, with upper case, lower case and digits. An account closes for a quarter of an hour after five failures in a row and opens again by itself. Nobody is made to change a password on a schedule. The provider keeps of a password only what Argon2 gives, with a salt.
- **Each entitlement profile is a group of the realm.** Someone who needs both identities and pseudonymised data holds two accounts: no account belongs to a group that opens identities and to one that opens pseudonymised data. Nothing reads the groups yet.
- **Reached over TLS by people's workstations**, a party the site declares like its resolvers: the flow `identity`, on port 443, under the TLS policy ([ADR 8](0008-internal-pki.md)). The provider shows the host's certificate, of which it holds a copy made again at each renewal.
- **No password opens the provider's database or its administration.** The database listens on its own host only and takes the provider in by the host's certificate. Deployment administers the provider with requests signed by a key made on the provider's host, which never leaves it; the account that registers that key the first time is made on the host while the provider is stopped, and removed by the tasks that made it.
- **What people do there is traced.** Sign-ins, refusals and administration go to the host's journal, hence to the trace store ([ADR 9](0009-traces.md)), under the identifier the provider gives each person. The provider keeps no events of its own.
- **The proofs try it.** They make two made-up people who hold no entitlement, one with an authenticator application and one without, and a client allowed everything a client can ask for; they sign in through the forms, hand a password over for a token, give wrong passwords until the account closes, propose passwords weaker than the recommendation, then remove what they made.

## Consequences

- Nothing asks the provider who someone is yet. Strong authentication is proven at the provider; it holds for access to personal data when each door opens sessions through it, which each door proves in its turn. Until then the référentiel's point stays unanswered.
- The `services` host carries a Java machine and a database server more: about 600 MB of memory in use on the lab.
- Two of the recommendation's rules are not applied yet: refusing passwords known to be commonly used, and renewing the passwords of administration accounts on a schedule. The provider has one password policy per realm; the second rule takes more than a setting. The registry names both, without a proof.
- Deployment brings back the realm's settings, not the steps of a sign-in flow that someone changed by hand. The proofs show such a change, since they sign in; mending it is by hand.
- A second factor is added at the first sign-in, on the password alone. How an account and its first password reach their holder is therefore part of the site's procedure; temporary passwords, changed at first use, come with the creation of people's accounts.
- Nobody but deployment could create an account at first. The people who manage accounts came with [ADR 13](0013-people-accounts.md), and the establishment's directory as their source with [ADR 17](0017-establishment-directory.md); a named administrator for the secrets store comes next ([ADR 10](0010-secrets-store.md)).
- The provider keeps the seeds of people's authenticator applications as they are in its database, as it would keep a client's secret. That database's disk and its backups are to be encrypted with the rest of the host.
- Root on the `services` host administers the provider: it reads the deployment key. That host already holds the certificate authority and the secrets store, and is reached through the bastion only.
- The provider's administration answers on the port people sign in on. Nobody can sign in to it, for want of an account there, and the proofs check that it grants deployment's client nothing without the key. Closing those paths to workstations takes a filter in front of the provider, which is not there.
- People's browsers must trust the site's root authority to reach the provider, or the site gives the provider a certificate of an authority the browsers already trust. The name people type is the host's until the site supplies one.
- One server holds the sessions. A second one means a port between servers, declared as a flow.
- The sign-in pages are the provider's own, in French. A theme of the platform's belongs with the portal.
- A new version of the provider is a new entry of the lock; the provider changes its database's schema itself when it starts. That path has not been taken yet.
- The proofs leave their trace: on a site, the trace store shows the made-up people, named `proof-…`, each time the deployment is proven.
- The provider's service is confined like the authority's, and its system-call filters follow the same inventory setting, off only where a host cannot install them.
