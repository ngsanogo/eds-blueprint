# 37. A file leaves only through the airlock

Status: accepted. The airlock's part of [ADR 2](0002-seven-zones.md).

## Context

A workspace holds a project's data ([ADR 34](0034-workspaces.md)). The référentiel allows a file out of that workspace only when it has been through the anonymisation the establishment documents (SEC-EXP-1), a person other than the requester has accepted it (SEC-EXP-2), and a failed automatic check stays in quarantine until someone entitled has reviewed it (SEC-EXP-3). A check that looks for an identifier, an individual line or a small count does not establish that the file is anonymous.

The smallest installation keeps the airlock on the workspaces' host. That host already has no route to the warehouse and no flow out except its backup. The airlock does not add one.

## Decision

**A file is submitted by the member's own session, and is screened before anyone can accept it.** The name is the database role of that session. A caller cannot name someone else. The screen refuses a column that names a person, a column that is one row of one person or one stay, a count below the site's threshold (10 by default), and, when the submission names the quasi-identifiers, a class smaller than k (10 by default). A file over its limit is refused whole. The report records the outcome, the reason codes and the number of rows. It never records a cell. It says the checks do not establish anonymity.

**Nothing is released to the requester.** A file the checks passed is released only when another person accepts it. A file the checks refused stays in quarantine: the same acceptance does not release it, and a review by the requester does not either. Someone else reviews it, and that review is what lets it out. The file cannot be replaced after it was submitted.

**The establishment still documents the anonymisation, and names who may accept.** The platform refuses the cases above and keeps the register (who asked, who accepted, the project, the digest, the report). It does not decide that a file is anonymous.

## What was not chosen

- **Releasing a passed file with no second person.** The requester would be the only control.
- **Letting the requester confirm a failed check.** The quarantine would be a button.
- **A separate database on the workspaces' host.** That host keeps one database ([ADR 23](0023-zone-databases.md)). The airlock is a schema the members cannot read. A site that gives the airlock its own host moves the schema with it; this decision does not.

## Consequences

- The workspaces' database gains the schema `airlock` and the account `eds_airlock`, which signs in from that host alone.
- SEC-EXP-1 stays partial: the matrix gives a workspace no flow out but its backup, and the checks and the report are proven, while the loaded firewall of a site is still to be shown for that claim.
- SEC-EXP-2, SEC-EXP-3.1 and SEC-EXP-3.2 are delivered for the register and the refusal. The designation of the people, and the conformity to the anonymisation criteria, stay with the establishment.
- The pages a member uses to submit a file are the next slice. What this one proves is that a file does not leave without the screen and the other person.
