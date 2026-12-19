# 9. Every host's traces go to one store, kept a bounded time

Status: accepted

## Context

The référentiel asks that access traces be kept between six months and a year, out of reach of the people they describe, and reviewed. Traces are born on every host: its services, its logins, its administrators' commands. Left there, they are within reach of whoever administers that host, and each host keeps them for as long as its disk allows, which is neither a minimum nor a maximum.

## Decision

- **One collector, in the `services` zone.** Every host sends its whole journal there through one declared flow (`traces`, tcp/2514). The store is a directory per sending address, holding one file per day of reception in UTC; each line is a JSON object. The collector's own journal goes into the store directly, under its own address.
- **RELP over TLS, both ends authenticated.** The transport is rsyslog, which Debian packages, speaking RELP: the collector acknowledges each line, and a host sends again what was not acknowledged. The sender checks that the collector's certificate carries the collector's name; the collector lets in only the certificates of the site's authority that name one of the platform's hosts. Both sides are held to the TLS policy of [ADR 8](0008-internal-pki.md).
- **Filed by where a line came from, not by what it says.** The sending address is what the network and the certificate establish; the host name inside a line is the sender's own word and is kept as such.
- **Nothing is dropped for being late.** A host that cannot reach the collector keeps what it has to send on disk and tries again within a minute. Delivery is at least once: a line is never dropped because the collector was away, and it can be kept twice.
- **The retention is one setting, bounded by the purge itself.** A day is dropped whole once older than the retention, by a daily purge that refuses any retention outside 185 to 364 days: a day holds traces up to a day apart and the purge runs once a day, so no trace leaves before 184 days, the longest six months there are, and none stays a year. The backups keep copies of the store up to 63 days, so the purge also refuses a retention that, with them, would reach a year: 301 days at most ([ADR 16](0016-backups.md)).
- **A trace's age is counted from the day the collector received it**, on the collector's clock: a host whose clock is wrong, or that lies, cannot have its traces dropped early. A trace normally arrives within the second. One that waited on its host while the collector was away is kept that much longer after it was written; the default retention, 270 days, leaves a month for that, copies included.
- **A host is collected from the day it joins**: the journal it had before is not sent.
- **A host's own journal is held to the same retention**, as one journal per host: a journal per user is never dropped once that user stops logging.
- **The collector restarts when its certificate is renewed**, since it reads it once, when it starts listening. A sending host reads its own each time it connects and is left running. Every host connects again after the collector restarts, so no session outlives a certificate.

## Consequences

- The store is the reference for what the référentiel calls traces. What reaches it later (the bastion's sessions, the workspaces' queries) falls under the same retention without anything more to prove about duration.
- The collector reviews the store every month and keeps its reports under the same retention ([ADR 19](0019-trace-review.md)).
- The collector is one more reason the `services` host matters: while it is down traces wait on their hosts, up to a gigabyte each, and nothing is lost short of that.
- RELP was chosen on a measure. Plain syslog over TLS, tried first, acknowledges nothing at the level of a line: of ninety lines a host wrote while the collector was away for ninety seconds, the first two never arrived. With RELP all ninety arrive within five seconds of the collector's return, none twice, and 1200 lines written at twenty a second across six restarts of the collector all arrive.
- A line can be kept twice. A host holds the last lines it sent as not yet acknowledged, up to a window, and sends them again when the collector restarts, which the collector does every day for its certificate. The window is set to 32 lines: in the measure above 152 lines were kept twice, against 797 with the transport's default of 128, and 32 still carries six hundred lines a second where a window of 2 carries ten. A copy has the same time, host, program, process and message as the line it repeats, and a later time of reception: whatever counts lines in the store counts those once.
- One case is not covered. A line a host sent to a collector that had just gone away is lost if that host's trace service stops before the collector is back: of sixty lines written through such a double outage, the first two never arrived. They remain in the host's own journal. This is why a sending host is not restarted when its certificate is renewed.
- A line carries what syslog carries: time, host, program, process, severity, message. Note, 2026-12-19: the account a line was written under, and the unit, go with it. The host's journal establishes them, whatever name the program gives itself; the unit is missing when the program ended before the journal looked. Its other fields stay on the host.
- Whoever is root on the collector can alter the store. A copy is made elsewhere every night ([ADR 16](0016-backups.md)), but root on the collector can delete that host's backups too: sealing the store against its own administrators (append-only storage, signed days, storage that refuses deletion) is not done.
