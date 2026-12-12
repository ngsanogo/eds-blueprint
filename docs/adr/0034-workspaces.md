# 34. A project works in its own workspace, under pseudonyms of its own

Status: accepted; carries out the workspaces' part of [ADR 2](0002-seven-zones.md). The engine of a session replaces what [ADR 3](0003-platform-baseline.md) left open for the launcher.

## Context

Nothing of the warehouse is usable until a project has a place to work (SEC-ESP-1, SEC-ESP-2). The référentiel asks for three things at once: the data of one project never meet another's, nor the warehouse; only what the project was allowed is there; and the pseudonym is drawn again, the way the warehouse's was (SEC-PSE-1), and kept only when the project is a cohort that will be followed. Queries are traced (SEC-JOU-1). The machines have no route to the Internet ([ADR 6](0006-flow-matrix.md)).

A workspace that could open the warehouse, or that kept the warehouse's pseudonyms, would undo the separation the zones are for. One that fetched a library at the moment it was needed would be a route out for the data.

## Decision

**A project exists only with a favourable opinion, and only until the day it ends.** The warehouse records it: the reference and the day of the opinion, the day it ends, whether it is a cohort, the years of birth and the sex it is limited to, and the tables it may hold. The tables are a closed list of OMOP's, never a note, a free text or a location. A project that is not favourable, that has ended, or that names no table, is not extracted. The committee that gives the opinion is the establishment's; the platform records that the opinion was favourable and refuses the rest. The list of opinions over a year is still for the portal.

**The extraction is done by the warehouse, and pushed.** The workspace's host never opens the warehouse. A service on the warehouse's host, which does not sign in from the network, settles who is included and copies the allowed tables to the workspace's database. The flow is the only new one: from the warehouse to the workspaces, on the database's port, with the warehouse host's certificate, as an account that exists on the workspace's server and on no other.

**A pseudonym is 128 bits drawn at random, in the database, once per person per project.** Nothing of the warehouse's pseudonym goes into it, nor into the number of a row. The same person in another project is drawn again. Visits are drawn again too. A cohort keeps those numbers and may gain people later; a project that is not a cohort does not gain people after the first extraction, and does not take back someone who left. Someone who leaves the warehouse, opposes, or has the use of their data restricted is no longer in the OMOP tables, and leaves every workspace on the next copy, which runs every minute. A cohort keeps the pseudonym, so the same person is shown again under it if the warehouse shows them again. The copy locks `omop.person` before it reads, the same lock a rebuild of those tables waits on, and it names the tables only: no view, foreign key or trigger from outside the schema points at them.

**The correspondence stays in the warehouse.** The workspace receives the new pseudonyms only. Its database has one schema per project. The account of a member can read its project's schema and no other, and cannot write it. What a member creates for the analysis is not this schema.

**R and Python are Debian's, installed on the workspaces' host, and nothing is fetched for a session.** `r-base-core` and `python3`. A session runs as a unit of systemd with no privilege, and, where the host can install the filters, with no network but the local socket of the database (`PrivateNetwork`, `RestrictAddressFamilies=AF_UNIX`). The lab's containers cannot install those filters, as for the platform's other services; the proof there is the firewall, which already denies every flow the matrix does not name, including from a workspace to the warehouse and from any host to the Internet.

**Queries are traced with pgAudit, on the workspaces' server only.** The server loads it and otherwise logs no statement. Each member's role asks for every read and every write. The lines go to the journal and from there to the trace store, which the member cannot reach. The warehouse's server does not load it: the service that copies would write the rows into the journal.

## What was not chosen

- **A view of the warehouse, with a pseudonym computed in the view.** The workspace would depend on the warehouse being up, and the correspondence would be one join away.
- **Letting the workspace pull.** Its host would have a route to the warehouse, which is the thing the separation forbids.
- **JupyterHub as the first door.** It is in Debian, and it is the launcher a later slice will put in front of these sessions. The session, the data and the trace do not depend on it, and the sign-in of a project member is the same exchange as the restricted team's door ([ADR 30](0030-reidentification-door.md)). Shipping the hub before the data were sealed would have traced nothing worth tracing.
- **A container runtime inside the lab.** The lab's hosts are containers without the rights to start another, and will stay so. On a server, the unit above is what confines a session; a rootless Podman image built from the same Debian packages can replace the unit later without moving the data, which is the part an auditor checks.
- **Drawing the pseudonym in the service.** The service would be the only thing that had to be honest. The database draws it, and refuses a project that should not be extracted.

## Consequences

- The warehouse's database gains a schema `project`, which the account that loads deposits cannot read. The account `eds_projects` prepares extractions and signs in from nowhere. Each project numbers its own rows from 1, in each table: one project's size does not fill the integer keys of another. A member whose date has passed, or whose project has ended, is no longer granted the schema.
- The workspaces' host runs PostgreSQL, as the other zones' hosts do, with pgAudit. Its backup is a dump beside the others.
- A project is recorded by the deployment, from a file the site keeps with its inventory, until the portal records it. An inventory without a project installs the workspace and extracts nothing.
- Someone who holds `eds_projects` and the warehouse's files can link a project pseudonym back to a warehouse pseudonym. They already read the warehouse. The workspace's host cannot.
- The pages a member opens, and the hub that starts the session, are the next slice of this decision. What this one proves is the place the session works in.
