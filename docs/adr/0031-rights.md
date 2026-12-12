# 31. The team says what someone asked for, and the intake zone does it in the warehouse

Status: accepted; goes on from [ADR 29](0029-requests.md) and [ADR 30](0030-reidentification-door.md)

## Context

Someone may ask the hospital for a copy of what the warehouse holds about them, to be in it no more, or that their data be kept and used no more while a dispute is settled (9.2). Holding no name there is no reason to answer that they cannot be found (9.6), and what is done has to start from their pseudonym (SEC-REI-1).

The restricted team could find that pseudonym, and nothing more. Someone then had to go to the warehouse with it. The warehouse knows three accounts: its tables' owner, whom nobody signs in as; the one that loads deposits; the one that will prepare extractions. None is a person's, and the référentiel wants the two zones kept apart.

## Decision

**A request says what is asked for.** Recording one for someone's rights now takes what they want (a copy of their data, to leave the warehouse, to be used no more, to be used again) and the day the hospital received it. A second person accepts it as before, and sees both. The pages show when the answer is due: a month after that day, and sooner for a copy: the CNIL gives eight days for health data, and two months when they are more than five years old. Whether that holds for a warehouse without names, which keeps both, is for the establishment's data-protection officer to say; a site sets the number of days (`reidentification_copy_within_days`), which is eight, the strictest, until it does. An answer stays due until the team has the copy in hand, and not only until it is made.

**Once it is accepted, who recorded it has it carried out, once.** Before someone is erased or restricted, they look the identity up and see whether it is who wrote: a number typed wrong is someone else's. When the table does not know the number there is no name to see, and the page asks to compare it with the letter. The database holds these rules, like the others: it refuses whatever it refuses of a consultation, to go on when nobody looked, a request that is about nobody's rights, and a second time.

**The service that loads deposits does it, on the same host, every minute.** It asks the nominative zone what is to be done, and is told a number of request and pseudonyms. The team's door gets no way into the warehouse, and that service no way to learn who it is about: it runs without the keys.

**Someone who leaves opposes.** Their numbers go to the register of oppositions ([ADR 26](0026-oppositions.md)), under the channel `demande`, in the same transaction as the order. They are then forgotten in both zones, as if a source had said so, and no later deposit brings them back unless a source says one day that they no longer oppose. To erase without opposing would last until the next deposit. Someone the warehouse has never heard of is written down too.

**Whoever asks for a restriction stays, out of sight.** What was deposited about them stays in `core`, where each new deposit goes on replacing it; the OMOP tables, which are all that studies read, have no row of theirs. The word goes to the same register as the oppositions, apart from them: sealed with the same keys, it outlives the person's pseudonym, so that someone who comes back to the hospital years later is still withheld. The nominative zone gives the warehouse the whole list at each load, each night, and when a request is carried out: someone is withheld from the first deposit that names them, and a warehouse brought back from a backup withholds them again. It says apart who may be used again: only that word shows someone again, and never a name that a list no longer has. Lifting it is another request, seen by two people like the others. The page reminds them that the person has to be told before.

**A copy is what the sources deposited**, row by row, under the names of the data dictionary, and not what OMOP makes of it: those are the data the person gave the hospital. Stays and prescribers are numbered in the copy, where the warehouse has pseudonyms. Codes come with their meaning when the site's vocabulary has it.

**It waits in memory, without a name, until the request is closed.** The service writes pseudonyms and values; the door puts the identity back when it hands the copy over, to who recorded the request and to nobody else, and each time is a consultation in the register. What they get is one file, in French, that prints and runs nothing. A copy is made again when the host started since, after an upgrade, and when someone it is about has left meanwhile: the one that names them goes first, whether the next can be made or not. It is made beside the deposits, which do not wait for it; one that fails is tried again an hour later.

## What was not chosen

- **A way into the warehouse for the door.** The one service people's browsers reach would have read every patient's data, and held the keys that name them.
- **A command an administrator runs with a pseudonym.** Administrators are not the team, and the pseudonym would have travelled by mail.
- **Erasing without opposing**, or asking which of the two is meant. The next deposit would bring back whoever was erased; the hospital's source is where a patient's record lives, and the platform cannot change it.
- **Leaving the rows in OMOP with a mark that studies would have to read.** One query that forgets it, and the restriction is void. A row that is not there cannot be used.
- **A view that hides them.** OMOP's tools read its tables; and each study would have paid for the condition at every query.
- **Correcting data here.** What a source got wrong is corrected at the source: its next deposit replaces what it had sent.
- **A file for machines** (portability). That right does not apply to a mission of public interest, which is what this platform is for. The establishment's lawyer may judge otherwise; the copy would then need a second form.

- **Freezing what is held of someone restricted.** The record a dispute is settled on is the one of the hospital's source. A frozen copy would go on being wrong once the source was corrected, and would outlive the time the référentiel gives.
- **Asking rectifications here.** They would have been recorded by those who cannot make them.
- **Naming, in the warehouse, the requests a restore lost.** It would have held the hospital's references beside the pseudonyms. It remembers how many there were, and no more.

## Consequences

- **Professionals do not exercise their rights here yet** (9.2 stays in part): the door finds patients, by the numbers of the sources. The nominative zone holds their number, sealed, and the warehouse their pseudonym.
- A restriction suspends neither the time data are kept, nor what a source sends next, nor a withdrawal the site decides: the page says so. Someone may need data the hospital needs no more (GDPR, 18.1.c): before it withdraws a table, the site looks at the restrictions it was asked for.
- **The person is still to be told**, within the month, that it is done, or why it is refused and whom they may complain to. The page says so; nothing can check it.
- The copy holds what the sources deposited, and not why, for whom and for how long the warehouse keeps it, nor the person's other rights: the establishment tells them so as it hands the copy over, and the copy and the page both say it must.
- Several numbers in one request are in one copy. They are those of one person, or of their children: the page says so, and nothing can check it.
- **A source that leaves the catalogue leaves its patients their rights**: the team names someone by any numbering the table of correspondence still holds, and not only by those the catalogue declares today.
- **Leaving is for ever here.** A source may say later that the person no longer opposes; their data then come with its next deposit, under a new pseudonym. The page says so before it is done, and advises to hand the copy over first when both are asked for.
- What was extracted for a research before someone left stays in that research: there are no workspaces yet, and this decision will be read again with them.
- Backups keep who left as long as they are kept. Brought back by a restore, they are forgotten again ([ADR 27](0027-retention.md)).
- The copy names a patient and leaves the platform on the workstation of someone who was allowed to open it. The page asks them to delete it once it is handed over; nothing can check that they do.
- Whoever holds the account that loads deposits reads the copies, as it reads the warehouse; they tell it nothing more.
- A copy is bounded (512 MB), and none is written when less than 64 MB would be left of the memory they are in, which holds the host's keys too. Someone whose data are more than that is not answered by the door, and the journal says so.
- **A nominative zone brought back from a backup has lost what was asked since.** The warehouse goes on withholding whoever was restricted; whoever was erased is forgotten again, but their opposition is not known any more, and their hospital's next deposit would bring them back. The warehouse remembers how many such requests there were: the night's run fails until the register holds as many again. It is a number and not a list, so that other requests recorded meanwhile count too: the team goes by the trace store, which has the references and the days ("rights exercised"), and by the hospital's letters.
- **Restored alone, that zone no longer knows whoever was first deposited since the backup.** The warehouse keeps them under pseudonyms that lead to nobody: no request finds those rows, to copy or to erase them. Both zones are therefore brought back from the same night, and the sources deposit again what they sent since.
- **Someone restricted is still counted, and never shown.** The weekly report of completeness and the list of codes without a meaning read `core`: they say what the sources send, hold no row and no number below eleven.
- What was extracted for a research before a restriction is not taken back, like what was extracted before someone left.
- The proofs carry out requests where made-up patients are deposited, and nowhere else. Each run deposits one under a number nobody had, who then leaves.
