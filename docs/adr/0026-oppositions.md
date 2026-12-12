# 26. Whoever opposes is forgotten, and the warehouse is told at every load

Status: accepted; adds to the deposit format of [ADR 20](0020-deposit-format.md) and to the table of correspondence of [ADR 21](0021-pseudonyms.md)

## Context

A patient may oppose being in the warehouse, by any means, and from the moment they are told of it (9.4). What feeds the warehouse must make that last (9.7). A hospital hears it in several places: a letter to its data-protection officer, a form handed over with the information, a box a nurse ticks in the record. It may hear it before any source has spoken of that patient, and the same source will speak of them again tomorrow.

## Decision

**An opposition comes in by the door everything comes in by.** The deposit format gains one table, `opposition`: who, whether they oppose or no longer do, how they said it, and the day. Any source the site declares may deposit it: the patient record, for the box ticked there, or the office that answers patients, with that table alone. It needs no other service, no other account and no other trace. The channels are a closed list, whose last entry takes any other means.

**What was said is kept, and the last word counts**, whichever source brings it and in whatever order. The same day, the opposition counts. A row a source no longer sends takes nothing back: silence is not a withdrawal. Who opposes a deposit that cannot be read must not be lost in a tolerance: one faulty row of that table has the whole deposit refused, whatever the catalogue allows its source.

**The register is in the nominative zone**, beside the table of correspondence, sealed with the same keys. It knows people by the mark their number has or would have there, so that someone no source has spoken of can oppose. The account that files what a deposit says can add to it, and neither change it nor read whom it is about.

**Whoever opposes is set aside before anyone gets a pseudonym**: every row about them, or about a stay of theirs. Their identity is not filed. The source is told how many of its patients were set aside.

**Whoever had a pseudonym loses it.** Their identity and their stays leave the table of correspondence, and their pseudonym goes to a list of those that stand for nobody. At every load, before anything else is loaded, the warehouse is told that list and takes out whatever it still holds of them, in what was deposited and in OMOP. So a run cut short is finished by the next, and a warehouse restored from a backup forgets again whoever left it since. The same is done of a stay the hospital had under another patient's name, and which turns out to be theirs.

**The account that pseudonymises still deletes nobody.** Two functions of the database do it with their owner's rights, and only for people whose last word in the register is an opposition.

## What was not chosen

- **A flag on the patient**, which every reader of the warehouse would have to respect: what is not there cannot be read by mistake.
- **A separate register with its own service and its own screen.** The portal will offer a form; it will write to this register.
- **Comparing the warehouse with the table of correspondence**, and taking out whoever is not in the table. It would do the same with no list to keep, until the day a table is restored empty and the whole warehouse goes.

## Consequences

- Who no longer opposes comes back with the next deposit that speaks of them, under a new pseudonym. Nothing ties it to the old one.
- An opposition holds for one numbering. Someone the hospital knows under two numbers, or who also is in a past research, is opposed for each number deposited: the office that answers them has to send each.
- The backups keep what they hold until they expire, 63 days at most ([ADR 16](0016-backups.md)). Restoring the nominative zone brings the register back to the night before: a source that always sends all its oppositions loses none. Note, 2026-12-12: those said to the restricted team are in no source, and are recorded again ([ADR 31](0031-rights.md)), which also says why both zones are restored together.
- Between a restore of the warehouse and the next deposit loaded, or the next night ([ADR 27](0027-retention.md)), the restored warehouse holds again whoever left it since the backup.
- What already left the warehouse is not called back. Nothing can leave it yet.
- The opposition of professionals, which the référentiel subjects to conditions (9.3), is not handled.
- Every table that names a stay has an index on it: forgetting a hundred people of a warehouse of 20,000 made-up patients takes 0.7 seconds on a laptop, with the database in memory, against 7 without them. Loading takes as long as before, and the database is 4% larger.
