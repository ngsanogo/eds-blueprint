# 36. OMOP is made anew beside the tables being read

Status: accepted; replaces how [ADR 25](0025-vocabulary.md) puts a new vocabulary in place

## Context

A new vocabulary changes the meaning of every code, and the OMOP tables are worked out again for everyone. ADR 25 did that in the tables themselves, and turned down new ones beside them: nobody reads the warehouse at night, and their rights and indexes would have to be kept equal by hand.

Neither holds any more. Requests of the restricted team are answered at any hour, and workspaces will read all day. And the warehouse was then measured at a hospital's size, on made-up data: a million patients, 69 million rows, four processors, 12 GB of memory. The work took 9 minutes, during which whoever looked a code up waited. The database went from 21 to 33 GB, for each row was written again beside the former one.

The same measure found that a first purge never ended. PostgreSQL expected nobody to leave, and went through the list of those who did once for each stay.

## Decision

**New tables are filled beside the others, and take their place at the end.** The transaction renames the schema `omop`, creates it again with empty tables, loads the vocabulary in them, fills them with the same SQL that a deposit runs, and drops the former ones. Until it ends, everybody else finds the former tables, by the same name. It is still all done, or nothing changed.

**Nothing is kept equal by hand.** Columns, constraints, indexes, rights, settings and the numbers already given are read from the tables that are replaced, in the database itself. A test compares all that the database says of the two, so that whatever a migration adds is either carried over or noticed. A table the product does not fill keeps its rows. What a site added and would be lost, a trigger or a policy on one of these tables, stops the work before it begins; so does, at its end, something outside the schema that depends on one of them, a view for example.

**Keys and indexes are made once the rows are in.** That is most of the time gained. A vocabulary that did not change is not copied: it is read where it is, and moves with the rest.

**Whoever reads goes first.** The exchange needs an instant when nobody reads. It is asked for during half a second, again every five seconds, for about nine minutes; then the work is given up and said to be. Whoever reads several tables as they are at one moment says so first (`hold`): without it they could find new tables, and see them empty. Whoever writes, a deposit, an opposition or the night's purge, waits for the whole of it, as before.

**The warehouse is measured at a hospital's size by the product itself.** `make scale` deposits made-up patients, as many as asked, and times on them what loads the warehouse, searches it, works it out again and empties it. The vocabulary there is a made-up one of a few dozen concepts: how long the millions of a real one take to read is for a site to see. Each step has a limit that grows with the number of rows, and a step that goes past it fails the run.

## What was not chosen

- **The same for each deposit.** A day's patients are a few thousand among a million: their rows are replaced where they are, in one to three minutes.
- **A column that says which version a row is of.** Every query of every study would have to know it.
- **Dropping the former tables later**, to need no instant without readers. Between the two, whoever asked to be forgotten would be forgotten in one copy only.

## Consequences

- Working OMOP out again takes 3 minutes instead of 9 at that size, the database ends as large as it began, and no reader waits. The disk still needs room for both meanwhile.
- The first purge of two thirds of those rows takes 8 minutes. Nights where little goes take 10 seconds.
- A first deposit of a million patients takes 40 minutes to load, once. PostgreSQL keeps in memory what it has to check until a table is in: 1.6 GB per million patients, beside the rest. A hospital with several millions gives its history in several deposits, each of some of its patients.
- Only the tables' owner can do this: the account that loads deposits still cannot change a table.
- A backup that asks for the tables in the very second of the exchange finds that one of them is gone, and fails, which its unit says. The night before's is kept, and the next one holds the new tables.
- A reader that goes on for longer than nine minutes keeps a new vocabulary from being applied. The copy of a project to its workspace does not: it says that it gives way, is stopped, and is made again ([ADR 38](0038-projects.md)).
