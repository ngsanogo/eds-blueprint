# 3. Platform baseline: Debian 13, Ansible, no Kubernetes

Status: accepted

## Context

The platform must be installable and operable by an average hospital IT department, offline, on hosts it provides, and an auditor must be able to check its hardening with a recognised tool. Every moving part added is one more thing to patch, to explain and to prove.

## Decision

- **Hosts**: Debian 13, configured by Ansible. No Kubernetes: the platform is a fixed set of services on a handful of hosts, and a hospital that cannot run a cluster must still be able to run this.
- **Packages first**: whatever Debian ships and patches is installed from Debian (PostgreSQL 17 with pgAudit, pgBackRest, nftables, auditd, chrony, Podman). Security updates then come from Debian's own channel.
- **Containers for the rest**: software Debian does not ship (identity provider, PKI, secrets store, workspace launcher) runs as rootless Podman containers managed by systemd (Quadlet), each image pinned by digest.
- **Hardening**: the ANSSI BP-028 recommendations, checked by OpenSCAP. Debian 13 packages OpenSCAP but not yet a Debian 13 profile; the profile comes from the upstream ComplianceAsCode release (Debian 13 ANSSI profiles since 0.1.78), pinned by version and checksum.
- **Network and encryption**: nftables with default deny on every host, mutual TLS between servers from an internal PKI, LUKS2 volumes with one key per zone.
- **The platform's own code**: see [4. Python](0004-python.md).

## Consequences

- The hospital's contract is short: blank Debian 13 hosts, network segments, and a directory to federate identities from.
- Every upstream artefact (container image, SCAP content, package outside Debian) is pinned and checksummed, and must be mirrored for an offline installation.
- Rootless containers cannot bind privileged ports or change the host's firewall: what faces the network is declared in the flow matrix, not discovered.
- Supporting another distribution would mean a second hardening profile and a second set of proofs; it is out of scope.
