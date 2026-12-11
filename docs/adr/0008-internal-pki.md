# 8. Each site has its own certificate authority; hosts renew their certificates themselves

Status: accepted

## Context

The référentiel asks that data flows to, from and inside the warehouse be encrypted to the rules of annex B1 of the RGS, and that servers exchanging data automatically authenticate each other by certificate, a password alone not being enough. Certificates issued by hand expire on a day nobody remembers, and a certificate that lives for years has to be revocable everywhere it is trusted.

## Decision

- **Every flow says what protects it.** A flow of the matrix declares its channel: `ssh`, `tls` or `cleartext`. A cleartext flow goes only to one of the hospital's own services (names, time, signed packages), says why, and is listed as such in the dossier. Nothing between two hosts of the platform is in cleartext.
- **A root per site, kept by its administrators.** `eds pki root` creates the site's root authority on the machine that deploys: an ECDSA P-384 key sealed by a passphrase, valid ten years. The root key never reaches a host. It signs one certificate, the issuing authority's, and then belongs offline until that authority has to be replaced.
- **An issuing authority in the `services` zone.** It is [step-ca](https://github.com/smallstep/certificates), installed from the lock of [ADR 7](0007-software-supply.md). Its key is generated on the host that runs it and never leaves it; only its certificate request travels to the root. It signs servers' certificates and no other authority.
- **Enrolment by a single-use token, renewal by the certificate itself.** At deployment a host receives a token, drawn on the authority and valid a few minutes, and exchanges it for a certificate carrying its name and its address. From then on the host renews its certificate on its own, proving who it is with the certificate it holds; the authority refuses a renewal without a certificate it signed.
- **Short lives instead of revocation lists.** A host's certificate lives a week and is renewed every day. A host that is withdrawn stops being renewed and falls out of trust within the week, with no list to distribute. The authority can stay down for days before a certificate expires; a host that stays off longer is enrolled again by the next deployment.
- **One policy, drawn from ANSSI's rules.** `src/eds/pki/policy.py` holds what a TLS endpoint may negotiate: TLS 1.2 and 1.3, forward secrecy on elliptic curves, authenticated encryption, keys on P-256, P-384 or P-521 or RSA of 3072 bits, SHA-2 signatures. The rules are those of annex B1 as ANSSI carried them on in its guide to cryptographic mechanisms (v2.04, then v3.00), read with its TLS guide. The services' configuration and the deployment proofs both derive from it.

## Proofs

- Product: no flow between two hosts is declared in cleartext; every TLS flow says who authenticates its caller.
- Deployment, on the site itself: every port listening beyond the loopback speaks SSH or TLS; each TLS service refuses TLS 1.0 and 1.1 and every suite outside the policy, and presents keys the policy accepts; a renewal is refused without a certificate, and with one nobody signed; every host holds a certificate of the site's root for its own name and address, in the first half of its life, with its renewal scheduled; no service account opens with a password.
- The dossier attaches what each TLS service was seen to negotiate.

## Consequences

- One point depends on the version of the rules that is read. A key exchange on Curve25519 works in a group of 253 bits: above the 250 bits asked for since 2020, below the 256 bits the 2014 text asked for. ANSSI's TLS guide accepts it and so does the policy; the authority, like most software written in Go, cannot be told to refuse it. A site held to the 2014 wording has to know this.
- The issuing authority's key is protected by a password stored beside it, readable by the authority's account only. It moves to the secrets store when the platform has one.
- The authority is a single host. While it is down nothing breaks for days; a site that wants more runs the deployment again on a second host of the zone, which this decision does not yet describe.
- The service's confinement by system-call filters is declared in the inventory and can only be turned off where a host cannot install them, which is the case of the lab's containers and of no server.
