# 19. The traces are reviewed every month: a program selects, a person reads

Status: accepted

## Context

The référentiel asks that traces be checked regularly, at least every two months and at the end of each period a project's members are entitled for (SEC-JOU-3). Two ways are allowed: monitoring that raises alerts an entitled operator handles, or programs that select the abnormal traces, read afterwards by an entitled operator. The trace store ([ADR 9](0009-traces.md)) holds every host's journal, one JSON line per trace, for six months or more: nobody reads that by eye.

## Decision

- **Programs select, a person reads.** The platform's review program selects; a holder of the `trace-reviewer` profile ([ADR 11](0011-entitlement-profiles.md)) reads what it selected and signs that they did. Alerts would need a channel the site provides and someone on call to answer them; the report needs neither, and says the same thing every time it is asked about the same days.
- **A report every month, written by the collector.** A timer on the host that keeps the traces writes, on the first day of each month, the report of the month before. A report missed while the host was down is written when it starts again. A site may ask for one every week instead. Periods follow one another: no day falls between two reports.
- **A report of any days, on demand,** for the end of a project's entitlement or an incident: `deploy/review.yml` has the collector write it, then hands every report over.
- **A period is made of the days on which the collector received the traces,** in UTC and by the collector's clock, the way the store files them and the retention counts them. Each trace thus falls in exactly one report, whatever time its host wrote on it; a trace that arrived more than an hour after it was written is selected for that. A trace kept twice by the transport counts once.
- **What it selects**, with thresholds a site may set:
  - **repeated failures**: five failed attempts within an hour by one account or from one address, whatever the door (a sign-in at the identity provider, an SSH connection, sudo); and every account the provider closed;
  - **hours**: every sign-in, every SSH connection and every action as root outside the site's working hours (Monday to Friday, 07:00 to 20:00, Europe/Paris, unless the site says otherwise). Note, 2026-12-12: what sources deposit is a door of its own, counted and not held to these hours, since a program deposits at night ([ADR 24](0024-intake-service.md));
  - **volumes**: a day on which an account did more than three times its median day of the period, and at least twenty times the same thing;
  - **collection**: a platform host that sent nothing on a day of the period, traces that arrived late, lines the program could not read. Note, 2026-12-19: and the lines that a host's journal says it did not keep, when a unit writes more than ten thousand in thirty seconds. It only says so when that unit writes again: a unit that floods the journal then ends is not told of;
  - **administration**: what administrators did as root, counted by person, host and day; and every SSH connection made with a certificate of the emergency authority ([ADR 15](0015-administrators-access.md)), which is never routine.
- **The report is in French**, for the reviewer: the days and hosts it read, how many traces, each selection with the rule that made it and its first traces, and a last part for the reviewer to fill in and sign. A JSON twin says the same for programs.
- **Reports are kept like the traces they quote:** in a store beside them, dropped by the same purge after the same retention.

## Consequences

- SEC-JOU-3 gets its two proofs: the selection, tried on made-up traces; and the schedule, on a deployed site, where the report of the proofs' own failed sign-ins selects them. The lab's report is a piece of the dossier.
- The review never drops a trace from the store; it chooses what a person reads first. Its thresholds are a starting point a site adjusts to what it sees.
- Recognising a trace depends on how its program words it (OpenSSH, sudo, the identity provider). A new version may word it otherwise: the report says how many lines of each program it read without recognising them, and the tests read lines in the wording of the versions the platform installs.
- Until the reviewer has a door of their own through the identity provider, an administrator hands the reports over, and sees, on the way, what was selected about administrators.
- A trace sent again after the collector was away more than a day counts twice; the absence itself is selected.
