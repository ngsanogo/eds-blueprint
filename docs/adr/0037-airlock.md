# 37. A table leaves a workspace once it was checked, and someone else accepted it

Status: accepted; the rule of the airlock's part of [ADR 2](0002-seven-zones.md)

## Context

A workspace holds a project's data ([ADR 38](0038-projects.md)). The référentiel lets only anonymous data out of it (SEC-EXP-1), once someone answerable has validated it (SEC-EXP-2), with a watch on what leaves (SEC-EXP-3.1); what an automatic check refuses goes to quarantine, and is looked at by someone trained and entitled (SEC-EXP-3.2).

No program can say that a file is anonymous. What one can do is what the statistical offices call a rule of thumb: refuse whatever a simple rule finds doubtful, and have a person look at it. The European guidelines for what researchers take out of such places ask for ten people at least behind every figure, and let no minimum or maximum out, for it is usually somebody's. The French health insurance publishes nothing about fewer than eleven patients.

## Decision

**Only a table leaves, as text, and it is written again on its way out.** The database reads the sheet, checks its cells, and keeps the file it writes from those cells. What was checked is what is read outside: no quotation mark or encoding makes the two differ, nor does another separator make a spreadsheet run what was not checked. What it cannot read it does not keep, nor a sheet with one of the characters it knows not to show, and it says why.

**Whoever asks names the columns that say how many people each line is about, and the checks refuse the rest.** A sheet goes to quarantine when:

- nothing says how many people a line is about, or the columns named for it are zero throughout: it may be one;
- a count is between 1 and 10, or is missing, or is no whole number: one left out may be worked out from the others;
- a title is one the rules know for what points to someone, a name, a number, an address, a birth date; or a value has the shape of an electronic address, a telephone, a national number or a pseudonym, however it is cut;
- a column or a line says it is a minimum, a maximum or a range;
- a cell is longer than the name of a concept, or is one a spreadsheet would run.

**Eleven is the same everywhere.** A site does not lower it, and need not: what the checks refuse is not lost, someone looks at it. An auditor reads one rule.

**Someone else decides, once.** Nobody decides on what they asked for themselves. What the checks passed is accepted or refused; what they refused leaves only if that person writes why it may. A refusal says why too. Until then they read the file, and whoever asked does not: the airlock gives it back to them in one way alone, once it is accepted. Undecided, an export lapses after a month.

**Whoever asks is the account of their own session in the database**, and neither their name nor their project is taken from them. That account is theirs in one project ([ADR 38](0038-projects.md)) and bears the name they sign in with, letter for letter: two people never share one, and someone who works on two projects is one person to whoever decides. Who decides comes through a service, which says who its user is as the identity provider told it, like the restricted team's ([ADR 29](0029-requests.md)).

**Whoever asked takes the file, for a week**, and nobody else. Once its export is closed the file is to be deleted, each night; backups keep it until they expire. The register is kept for ever: the project, who asked, when, the file's name and its SHA-256, its lines, what the checks said, who decided, when and why, and when it was taken. The airlock writes each of these steps in the server's log, which the collector of traces receives, and neither what the file is called nor what was written about it.

**A report is written for each export**, which the pages will hand over with the file. It is made from the register, holds no cell, not even a title, and says what the checks do not see: that a name under an ordinary title looks like any word, that the columns of counts are the ones the person named, that a small count may be worked out from a difference, that a value nearly all of a group shares tells about each of them, that a sum may be one person's.

## What was not chosen

- **Letting whoever asks say the threshold, or a site lower it.** The first is no control. The second would have made two dossiers say the same sentence about different rules.
- **Asking for the quasi-identifiers and for a *k*.** When each line is about eleven people at least, every group of lines is too: a check that cannot fail would have looked like one more guarantee.
- **Guessing the column of counts from its title.** One line per patient passed as soon as no title was known. What is not declared is refused.
- **Refusing for good what the checks refuse.** Beds are not patients, and a rule does not know. It would have sent people round the airlock.
- **An account of the database for each person who decides.** They work in pages, where the identity provider says who they are; an account nobody signs in to would have proved nothing.
- **Knowing every way to name a column.** The words that hospitals' files use are written family by family, and will miss some. Someone looks at every file, and the report tells them so.
- **Any kind of file.** A figure, a model or a document cannot be read by a rule. They will come, if they do, with the check that suits them.

## Consequences

- The database of the workspaces gains the schema `airlock`, and the account `eds_airlock`, which signs in from nowhere yet. **This is the rule; the pages come next**: those where people read a file, decide and take theirs, what deletes the files of closed exports each night, the report, and the message that warns whoever decides that something is in quarantine. Until then no file leaves at all.
- The workspaces' host sends nothing but its backups and what every host sends, as before. That no file leaves another way is to be proven on an installation with the members' own door.
- The checks take the requester's word on which columns count people. Someone who lies passes them, and meets the person who decides; the register keeps the rank of those columns, not their titles.
- The same person with two accounts at the identity provider is two people here, as for identities. The register of entitlements has to see to it.
- **A file that waits keeps the lines of someone who has left since**, until it closes: a month at most, then a week once accepted.
- The establishment documents why what it lets out is anonymous, and names who decides.
- What was asked out outlives the project, and the right of whoever asked: an export may be decided after its workspace is closed or its member gone, and taken in the week that follows. It lapses like any other.
- pgAudit writes in the journal what a member asks as they wrote it ([ADR 38](0038-projects.md)). What the members' door gives them to ask for an export must pass the sheet and the note as parameters, which it does not write.

Sources: Eurostat and Data without Boundaries, *Guidelines for output checking* (the overall rule of thumb; maxima, minima and percentiles); the terms of use of the French health insurance's open data.
