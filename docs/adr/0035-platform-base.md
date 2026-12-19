# 35. The platform's base: ordinary Debian hosts, services of systemd, no cluster

Status: accepted; supersedes [ADR 3](0003-platform-baseline.md)

## Context

ADR 3 chose Debian 13 and Ansible, and announced containers for whatever Debian does not package. Every component written since went another way: each is a package or a checked archive that systemd runs, and no container runs on a host. Notes were added to ADR 3 one after the other until it no longer said what the platform is.

The question behind it has not moved. The platform must be installed and kept by an average hospital IT department, on hosts it provides, without the Internet, and an auditor must be able to say what runs there. Kubernetes and the others can be adopted if they make that better, so they were weighed again.

## Decision

**Debian 13, configured by Ansible, on hosts the hospital provides.** They may be virtual machines or not, as long as each has a kernel of its own: filtering, disk encryption and system audit are the kernel's.

**Each component is a service of systemd.** The authority, the secrets store, the identity provider, the restricted team's door and the services of the intake, which share one, each run under a system account, confined by their unit; the reports on the warehouse run so too, as the database server's own account, `postgres`, and what keeps the projects' workspaces and copies to them, as an account of its own. What acts on a whole host, or on what root alone may read, runs as root: backups, the renewal of the host's certificate, the purge and the review of the traces, the store of administrators' sessions, the renewal of their passwords, the sources' door and what takes their files. The units of the purge and of the two renewals confine nothing yet. PostgreSQL, Java, the Python libraries, rsyslog, OpenSSH, sudo and nftables come from Debian; Keycloak, OpenBao, step-ca and Kopia from the software lock ([ADR 7](0007-software-supply.md)). Corrections then come by two ways a hospital already knows: its mirror of Debian, and a deployment.

**One way to run things, until researchers sign in.** A researcher runs code nobody reviewed, in an environment that must be thrown away with the project. That may be what a container is for, and it is the only place where one could be. Today the workspaces' host has Debian's R and Python and a database ([ADR 38](0038-projects.md)), and nobody signs in there: the decision on the members' door will say whether a container is needed, and where its images come from on a site without the Internet.

**What is in no role yet is written as missing, and nowhere as a decision carried out**: hardening against ANSSI's BP-028 recommendations, one encrypted volume per zone, system audit, applying Debian's corrections, and pointing the hosts at the hospital's own servers for names, the time and packages, which each site does its own way until then. Hardening, encryption and audit need a real kernel to be proven, and so do the filters of system calls that the units declare: the lab's containers cannot install them.

## What was not chosen

- **Kubernetes.** It answers questions this platform does not have: many copies of a service, moved between many machines. Here each service has one place, which the separation of zones dictates, and a zone's host is what an auditor can point at. A cluster would put every zone under one control plane. The `services` host already holds much of that power, for it signs the certificates of hosts and administrators; but filtering bounds what it can open, and a control plane has a way to every host that filtering does not bound. And it must itself be installed, upgraded and kept offline.
- **Containers for the components**, as ADR 3 had it. Each would bring its own copy of a distribution, whose corrections wait for its publisher, and a registry to run on the site. Confinement by systemd gives most of what was expected of them.
- **One host for everything.** It is simpler, and gives up what the référentiel asks first: that whoever reaches one zone does not reach the next. Such an inventory is refused. A way to try the product on one machine, with made-up data and never as a site, would be another thing, and is not decided here.
- **Another distribution beside Debian.** It would double the proofs.

## Consequences

- The smallest site is five hosts ([ADR 41](0041-zones-on-a-host.md)). That is the price of the separation.
- The site's contract is short: blank hosts, the addresses of its own services (names, time, packages, directory, mail, storage for backups), its administrators and their workstations, the systems that deposit, the workstations of those who sign in, and who its data-protection officer is.
- A component whose publisher offers nothing but an image cannot be adopted as it is. It has not happened.
- Nothing restarts a service on another host when one is lost: it is deployed again, and what it held is brought back from the backups by hand ([ADR 16](0016-backups.md)). A hospital that wants less interruption asks it of its virtualisation.
- [`docs/architecture.md`](../architecture.md) says what is true of the whole platform today. A decision that stops holding is superseded by a new one, as here, and no longer annotated.
