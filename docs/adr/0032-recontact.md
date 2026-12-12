# 32. A study describes the people it looks for, and the team writes to those the warehouse finds

Status: accepted; goes on from [ADR 29](0029-requests.md), [ADR 30](0030-reidentification-door.md) and [ADR 31](0031-rights.md)

## Context

A hospital may write to patients to offer them to take part in a study, when that is needed and it can say why. The référentiel (SEC-REI-2) sets the way: medical criteria give pseudonyms, the table of correspondence gives the identities of those pseudonyms alone, and they serve for that and nothing else. It also lets a hospital look identities up to warn people of a danger (5.5), without saying how; those who were given a drug are known by what happened to them too, so the same procedure serves.

The restricted team's door takes pseudonyms. Someone had to find them first, and nobody can: no person signs in to the warehouse, and its workspaces, once they exist, will give each project pseudonyms of its own, which mean nothing to the table of correspondence.

## Decision

**A request may say what happened to the people it is about.** For a study or for a danger, and for no other purpose, whoever records it gives up to ten criteria: a diagnosis, an act, a drug, or a result compared with a number; under which codes, between which days; which the person has had, or has not; with their sex and years of birth if need be. They are written in the terms of the data dictionary, which are those of the hospital's own records. A short code stands for all that begin with it. At least one says what the person has had: a list of everyone who was *not* given something is nobody's list.

**The account that loads deposits looks for them**, as it answers people's rights: within minutes, on its host, without the keys. The door still has no way into the warehouse. It reads whom studies may read, so that nobody whose data are restricted is found, and leaves out whoever the warehouse knows to have died. It is a service apart: a search may last minutes, and nobody's rights wait for it.

**The people are settled before anyone accepts.** The second person reads the criteria in words, which codes no row of the warehouse bears, and how many people were found. They accept those people, and not whoever will meet the criteria the next day. They do not read the pseudonyms, which would tell them nothing.

**Whoever wrote the criteria is told nothing before that.** The sex, the year of birth and the day of one act are enough to describe one person, and a count of one or none then answers any question about them. So the person who records a request learns neither how many people it describes, nor that there is nobody, nor which codes the warehouse does not know; only that they were looked for. The database holds this: no account reads what was found, one function says it to someone other than who recorded the request, and it is destroyed if they refuse, or if nobody decides.

**A request that describes nobody, or more than ten thousand people, can only be refused**, by someone who sees which. "Nobody" is an answer too when the criteria may describe one person, and the page asks not to pass it on then. Otherwise they say what to change, and the criteria can be taken up in another request.

**What comes out is what it takes to write to them**: the patient's number and whose it is, name, first names and date of birth. Neither the sex nor the national identifier, nor the pseudonym, nor what was found about them. It is read on a page or taken as a spreadsheet, for the tool that prints the letters. Each time is a consultation in the register and in the trace store, which both say when it left as a file. A request that names pseudonyms, for the same two purposes, shows on its page which is whose, and its file does not.

**Whoever opposes or has the use of their data restricted meanwhile is not written to for a study**, even under a request already accepted, and even before the warehouse has forgotten them: the database holds the rule at each consultation.

**A warning is another matter, and only in part.** Whoever opposes is out of the warehouse, and no list it chose gives them any more, a warning's neither. Someone restricted after the search is still given to be warned of a danger: the list was accepted for their own safety. Someone restricted before it is not found, since the warehouse shows them to nobody. Whether restricted data may serve to warn the person they are about is for the data-protection officer to say; until then the platform does not reach for them, and the form says that its list is not complete.

## What was not chosen

- **Criteria written as a query.** Two people have to understand what they record and accept, and a query reads whatever its author wants.
- **OMOP's own concepts.** They depend on the vocabulary each site installed, and no French act has one. The codes of the sources are there on the first day, and are those the protocol is written with.
- **Looking again when the request is opened.** More people might be there than were accepted.
- **Telling whoever writes the criteria how many people meet them**, so that they correct them by themselves. It would be a way to question the warehouse about anyone, alone, that the register would only show afterwards. It costs a colleague's time when a code is mistyped.
- **Showing the second person small numbers as "fewer than eleven".** They accept a request about these very people, and may have to refuse one because there is only one.
- **Writing the letters, or sending them.** The hospital's administrative records have the address, whether the person died, and whom they want to be written to. The platform has none of that: the page says where the address is, and to check that the person is alive.

## Consequences

- The criteria stay with the request, in the register, like its purpose. They name nobody, and may describe one person: once the request is refused or lapses, nothing says any more whether they did.
- Two people who agree can question the warehouse about someone, as they can look anyone up. The register says what they asked.
- "Has not had" means that no row of the warehouse says so. The form says it.
- A result is compared as a number. The dictionary may take one analysis in two units, which it holds equal.
- The list is a file on the workstation of someone allowed to open it, and says that the people on it have what the study looks for. The page asks them to delete it once the letters are gone; nothing can check that they do.
- **A death the hospital was not told of is not known here either.** The page asks to check it. Nor does the platform record that someone does not want to be written to again: the hospital takes them out of the list.
- Someone found by a result found it as the laboratory wrote it: `< 5` is at most 7, and is not said to be at most 3.
- A search reads whole tables: there are as many kinds of criteria as of codes, and an index for each would cost every load. Measured on a made-up warehouse of half a million people and 65 million rows, whose server had two processors and 3 GB of memory, one diagnosis took a second and ten criteria half a minute. One that lasts ten minutes is stopped, its request is closed and says so, and the others are answered. One that comes while the site's vocabulary is being replaced waits for the next run.
- A site that holds real patients cannot prove this point by itself: the proof deposits made-up people, which only the lab takes. There the dossier leaves the point to be established, as it does for 9.2 and SEC-REI-1, and the establishment answers it by itself.
- What the establishment owes is not here: why it needs to write to these people, and what the letter says.
