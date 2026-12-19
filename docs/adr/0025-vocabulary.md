# 25. What a code means is the site's to give

Status: accepted; carries out on a site what [ADR 22](0022-warehouse.md) leaves to it; the new tables are put in place as [ADR 36](0036-omop-made-apart.md) says

## Context

OMOP says what a code means by the number of a concept, and these numbers come from a vocabulary. OHDSI publishes it on the site Athena, about twice a year, to whoever accepts its licences and those of the classifications in it. The product can neither ship it nor fetch it for a site. Without it, every code of the warehouse is kept and none means anything, and no study written elsewhere runs.

A vocabulary is never enough. It maps no French act, for one, and a hospital has codes of its own.

## Decision

**A site gives two files, named in its inventory.** One is the archive Athena gave it, as downloaded. The other is its own: a list of codes, each with the concept the site chose. Deploying applies them when either changed, and does nothing otherwise. A vocabulary is part of what a site is, like its sources: what is deployed says which one is in use.

**They are applied whole, or not at all.** The new vocabulary, the site's file and the OMOP tables worked out again for everyone are one transaction. An archive cut short, a table of other columns, or a line that names a concept of the wrong kind changes nothing, and is told with its line. Nobody ever reads a warehouse half in one vocabulary and half in another.

**The site's file comes first**, before what OHDSI says of the same code. Each concept in it must be held by the vocabulary, be a standard one, and be of a kind the code can have. A new vocabulary that withdraws one stops the deployment: the site decides what to say instead.

**The codes without a concept are listed on the warehouse's host**, the commonest first, in the form of the site's file: whoever maps codes fills the list in and the site gives it back. The list is made again every week, and whenever an administrator asks for it: a site gives its vocabulary first, and its sources deposit after. A code that fewer than eleven people bear is counted and not listed, for that person has no need to learn that somebody has a rare disease. The list stays on the host: nothing leaves the warehouse's zone before there is an airlock to leave it by.

**It is saved as files.** The nightly dump leaves the vocabulary's rows out, and the backup takes the two files beside it, which do not change from one night to the next. After a restore, deploying applies them again.

## What was not chosen

- **Downloading the vocabulary** from the platform would send a site's account at OHDSI through it, and open the warehouse's zone to the Internet.
- **Swapping in new tables beside the old** would spare readers a wait of the length of the work. Nobody reads the warehouse at night, and the rights and indexes of a second set of tables would have to be kept equal to the first's.
- **Usagi's file format** for the site's own file: it is OHDSI's tool for mapping codes, and what it saves is the state of its own work.

## Consequences

- The work takes the time the vocabulary and the warehouse ask for, and no deposit is loaded meanwhile: the intake waits. A made-up vocabulary of a million concepts, eight million relations and fifteen million ancestors took 19 seconds to apply on a laptop, with the database in memory and 5,000 patients in the warehouse; the site's file alone, 3 seconds.
- The server's disk needs room for both vocabularies until the transaction ends.
- A concept's number in a result has a meaning only with the version of the vocabulary: `omop.vocabulary` holds it, as OHDSI publishes it.
- The list says which codes mean nothing. How complete the data is, source by source, is still to be reported.
