# 3. Platform baseline: Debian 13, Ansible, no Kubernetes

Status: accepted; partly implemented, superseded in part by [ADR 7](0007-software-supply.md) (how software outside Debian is installed)

## Context

The platform must be installable and operable by an average hospital IT department, offline, on hosts it provides, and an auditor must be able to check its hardening with a recognised tool. Every moving part added is one more thing to patch, to explain and to prove.

## Decision

- **Hosts**: Debian 13, configured by Ansible. No Kubernetes: the platform is a fixed set of services on a handful of hosts, and a hospital that cannot run a cluster must still be able to run this.
- **Packages first**: whatever Debian ships and patches is installed from Debian (PostgreSQL 17 with pgAudit, pgBackRest, nftables, auditd, chrony, Podman). Security updates then come from Debian's own channel. Note, 2026-12-11: partly implemented. From Debian the roles install nftables, rsyslog, sudo, OpenSSL, the OpenSSH client, and PostgreSQL and OpenJDK for the identity provider. No role installs or configures pgAudit, auditd or chrony yet. Podman is not installed (see the next note). pgBackRest is not used: backups are made with Kopia, which saves the identity provider's database as a dump ([ADR 16](0016-backups.md)); how the warehouse's database is saved will be decided with the warehouse. Note, 2026-12-12: the same way ([ADR 23](0023-zone-databases.md)), which also sets up every PostgreSQL server of the platform; pgAudit waits for the workspaces.
- **Containers for the rest**: software Debian does not ship (identity provider, PKI, secrets store, workspace launcher) runs as rootless Podman containers managed by systemd (Quadlet), each image pinned by digest. Note, 2026-12-11: superseded by [ADR 7](0007-software-supply.md) for the PKI ([ADR 8](0008-internal-pki.md)), the secrets store ([ADR 10](0010-secrets-store.md)) and the identity provider ([ADR 12](0012-identity-provider.md)): each is installed from the software lock, as its publisher's Debian package or as an unpacked archive, and runs as a systemd service. No container runs on a host, and neither Podman nor Quadlet is used. The workspace launcher is not built; for it this decision stands until another replaces it.
- **Hardening**: the ANSSI BP-028 recommendations, checked by OpenSCAP. Debian 13 packages OpenSCAP but not yet a Debian 13 profile; the profile comes from the upstream ComplianceAsCode release (Debian 13 ANSSI profiles since 0.1.78), pinned by version and checksum. Note, 2026-12-11: not implemented yet. No role applies these recommendations or runs OpenSCAP, no proof covers hardening, and the upstream profile named here has not been run against a host of the platform.
- **Network and encryption**: nftables with default deny on every host, mutual TLS between servers from an internal PKI, LUKS2 volumes with one key per zone. Note, 2026-12-11: partly implemented. nftables with default deny ([ADR 6](0006-flow-matrix.md)) and TLS between servers from the internal PKI ([ADR 8](0008-internal-pki.md)) are deployed, with their proofs. LUKS2 volumes are not: no role encrypts a disk.
- **The platform's own code**: see [4. Python](0004-python.md).

## Consequences

- The hospital's contract is short: blank Debian 13 hosts, network segments, and a directory to federate identities from.
- Every upstream artefact (container image, SCAP content, package outside Debian) is pinned and checksummed, and must be mirrored for an offline installation.
- Rootless containers cannot bind privileged ports or change the host's firewall: what faces the network is declared in the flow matrix, not discovered.
- Supporting another distribution would mean a second hardening profile and a second set of proofs; it is out of scope.

Note, 2026-12-11: the consequences above are those of the decision as it was taken. Today the site's contract also names its resolvers, time servers, package mirror and administrators' workstations ([ADR 6](0006-flow-matrix.md)) and a storage for backups ([ADR 16](0016-backups.md)). The only upstream artefacts are the entries of the software lock: there is no container image and no SCAP content.
