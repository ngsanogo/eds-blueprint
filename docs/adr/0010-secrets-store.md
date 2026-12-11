# 10. Secrets are kept in a store that only its administrators open

Status: accepted

## Context

The platform makes secrets of its own: the password that opens the issuing authority's key today, the keys of the encrypted volumes and of the backups tomorrow. A secret written beside what it protects protects it from nobody who reads that disk, a backup of it included. The référentiel asks for an operational procedure of key management: where keys are, who can use them, and what is recorded of it.

Note, 2026-12-11: the backups' keys did not go to the store. They stay with the administrators and, for unattended runs, in a file root alone reads on each host ([ADR 16](0016-backups.md)). Encrypted volumes are not implemented.

## Decision

- **One secrets store, on the `services` host.** It is OpenBao, taken from the software lock ([ADR 7](0007-software-supply.md)). It keeps what it is given encrypted on that host's disk, each secret with its versions.
- **Opened by people, never by itself.** The key that seals the store is split into shares when the store is created, three by default, two of which open it; the role refuses a store that one share opens. The shares are written on the machine that deploys, in the directory the site's inventory names, and nowhere else: they are the administrators' to hand out and keep apart. The store holds nothing that opens it. After each start of its host it is sealed, until enough shares are brought back (`deploy/unlock.yml`).
- **Reached from its own host only.** The store answers on a socket of the `services` host, which root alone reaches, and listens on no network address: no flow is declared for it, and its confined service may not open a network socket at all. Deployment reaches it through the administration channel. It gets a network listener, with its flow and its proofs, when a service on another host needs a secret.
- **Every request is recorded**, granted or refused, in the journal of its host, which goes to the trace store like any other trace ([ADR 9](0009-traces.md)). The store does not answer a request it cannot record.
- **The issuing authority's key password moves there**, as [ADR 8](0008-internal-pki.md) announced, with the password of the key that signs enrolment tokens. The authority reads its password from a file kept in memory, which the administrators give it back when they open the store; while it has none, it does not start. The other password is lent to the authority's host, in memory, for the time of signing a token.
- **A secret is written once.** Deployment files a secret only when the store holds none under that name: replacing one is a procedure of its own, not a side effect of deploying.

## Consequences

- No disk of the `services` host, and no backup of it, holds what opens the authority's key: only the sealed store and the people who hold its shares do. The deployment proofs look for that password on every disk of the host and find the store's seal to be shares held by people.
- A restart of the `services` host needs the administrators. Until they open the store, the authority issues and renews nothing; hosts' certificates live a week and are renewed daily, so the platform has days, not minutes. Traces and filtering do not wait for the store.
- Whoever holds enough shares, or the administrators' token, reads every secret. The token is the one the store gave when it was created: it is kept with the shares and used by deployment. It gives way to named administrators when the platform has identities. Note, 2026-12-11: the platform has identities since [ADR 12](0012-identity-provider.md), and named administrators of the store are not implemented yet: deployment still uses the token made with the store.
- Losing the shares, or the store's directory, loses the secrets. For the authority that means making the issuing authority again from the site's root, which is what the root is kept for. The store is saved while stopped, and so comes back sealed ([ADR 16](0016-backups.md)).
- The store runs on one host, on storage made for one server. A second server, or a copy taken while it runs, means moving it to replicated storage, which opens a port between servers.
- What the store recorded before its host sent traces, on the first deployment, stays in that host's journal ([ADR 9](0009-traces.md)).
- The confinement of the store's service by system-call filters follows the same inventory setting as the authority's, off only where a host cannot install them. Which sockets the store opens was read from a trace of its system calls: its own, and one to the kernel.
