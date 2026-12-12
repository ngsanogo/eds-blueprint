# 27. What was kept long enough, or is needed no longer, is destroyed at night in both zones

Status: accepted; completes [ADR 20](0020-deposit-format.md), which keeps old rows out, and [ADR 26](0026-oppositions.md), which has the warehouse forget

## Context

The référentiel lets a warehouse keep health data twenty years from the day it was collected (7.2), asks that identities go once the data they belong to has gone (7.2), and that what is past its time be anonymised or destroyed (7.3). A past research is kept for as long as its protocol says, when that is shorter. The check of a deposit already leaves out what is too old on the day it comes. Nothing took out what grows old in the warehouse. The référentiel also asks that data which no longer appears necessary be destroyed (5.7): a site may find that a source, or a kind of data it gives, serves no study.

## Decision

**The site says how long, in its catalogue of sources**, which its committee validates: `retention_years`, twenty when it says nothing, and never more. A research also has its last day there (`kept_until`). The check of a deposit and the night's run read the same file and follow the same rule, so that what is destroyed one night is not let in again the next morning.

**The rule is the check's.** A row goes by its own day of collection, or because the stay or the patient it refers to goes, as the same source gave them. When two sources speak of one stay, each one's rows are judged apart. All that a research gave goes the day after its last one; the warehouse holds that day too, so that a research taken off the catalogue does not stay for ever.

**What the site needs no longer is said there too** (`withdrawn`): a source, whole or some of its tables, with the decision and its day. It goes the same night, whatever its age. A catalogue that withdraws what a source still deposits is refused, like one that withdraws the stays and keeps what was done during them.

**Every night, before the backups**, the service of the intake zone takes those rows out of what was deposited, and works out again the OMOP tables of whoever lost one. Destroyed, not anonymised: what is left of a patient whose care is twenty years old is worth less than the risk that they are recognised.

**Whoever has nothing left is forgotten in the nominative zone too**: their number, their identity, their stays; and so is a prescriber no prescription names any more. That zone commits first: if it cannot be told, nothing is destroyed that night, and the run fails where an operator sees it.

**Each zone tells the other who has left it.** The warehouse keeps the pseudonyms that are gone from it, as the nominative zone already keeps those it has forgotten. Each tells the other, every night and before each deposit: either of them, brought back from a backup, forgets again whoever left it since. A pseudonym is told for a hundred days; the oldest backup is sixty-three days old at most ([ADR 16](0016-backups.md)).

**One run at a time.** A deposit is filed in one zone, then loaded in the other. Whoever was forgotten between the two would be loaded under a pseudonym nobody has any more: a lock on the host keeps the night's run and the loading apart.

**Each run leaves a line in the warehouse** that its own account can neither change nor remove: the first day still kept, the rows destroyed by table, the people, the stays, and the decision that took some of them out. Numbers alone for the rest.

## What was not chosen

- **Keeping the day of each stay in the nominative zone**, for it to judge by itself: that zone holds identities and no care ([ADR 21](0021-pseudonyms.md)).
- **Taking out of the nominative zone whoever the warehouse does not hold**: a warehouse brought back empty would have everyone forgotten.
- **Partitioning the tables by year**, and dropping a year at a time: a row may go before its year does, with its patient or its research. The measures below do not ask for it.

## Consequences

- Nothing is kept more than a day past its time, on a site whose intake host runs every night; what the backups hold, sixty-three days more.
- A patient whose identity no one has checked for as long as the retention goes with everything that source says of them. The day a source gives is that of the last check: an extraction that gives the day the record was opened instead would lose its oldest patients. The report of each deposit counts the rows left out for it.
- A site that shortens its retention, or withdraws a source, has that data destroyed the next night. The deployment does not do it at once: a mistake can be corrected until then, and a backup brings back the rest.
- The account that pseudonymises can now have anyone forgotten whose pseudonym it knows, and it knows them all. The server writes in its log, which goes to the trace collector, how many people each request took out.
- Wards, and the geographic codes of a list, stay when the last row that names them goes: they are nobody's.
- The register of oppositions has no end: an opposition lasts.
- On 20,000 made-up patients (1.4 million rows), on a laptop and with the database in memory, a night with nothing to destroy takes half a second, one day's rows one second, and half of the warehouse five.
