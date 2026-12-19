# 38. A site declares its projects, and every workspace is kept to that

Status: accepted; supersedes [ADR 34](0034-workspaces.md), and carries out the workspaces' part of [ADR 2](0002-seven-zones.md)

## Context

ADR 34 gave each project a schema on the workspaces' server, filled every minute by the warehouse. It was read again before anything was built on it, and did not hold what it said.

- The rows of a project were numbered in the warehouse's order. Two projects about the same people gave them numbers in the same order, so that one could be laid over the other.
- Whoever opposed after a project had ended stayed in its workspace. One copy that failed kept everybody else's withdrawals from being made.
- A member taken off the list went on reading. Someone who worked on two projects had one account, whose session joined both.
- Every row of every project was written again each minute, which a hospital's volume does not allow.
- A project came with whole tables: the référentiel asks for the data it needs (SEC-ESP-2.1), and for no identifying detail that was not justified (5.6).
- Nothing on a site recorded a project.

No release held any of it, and no site uses it. It is replaced, and not mended.

## Decision

**One file of the site says everything.** `projects.yaml`, beside the inventory, holds for each project the committee's opinion and its reference, its last day, whether it is a cohort, whom and which days it is about, the tables, columns and codes it asks for, and its members. `eds projects` checks it and prints it in French for the committee. The deployment checks it before any host is touched. The portal will write that file one day; it will not replace it.

**Every minute, the workspaces are brought back to what that file says.** First whoever left what studies read, because they opposed, were erased, are restricted or were kept long enough, leaves every workspace: that needs only the two servers, and neither a readable file nor a copy that succeeds. Then both what the warehouse records and what the workspaces' server holds are compared with the file. A project that ended, or whose opinion is no longer favourable, loses its data, its accounts and its correspondence. Someone who is no longer a member loses their account, and their open sessions end. A workspace that holds another copy than the last one made, after a backup was brought back for example, is emptied. So is one whose data are more than seven days old because its copies fail: what the warehouse corrected or destroyed since would still be in it. So is one where something an administrator added holds the rows of someone who left: rather no data than theirs. Each of these is done on its own, and waits a minute at most for what another session holds: what cannot be done is said each minute, and keeps nothing else from being done, for that project or for another. This pass copies nothing, so that nothing of it waits for a copy.

**A copy is made each night, and when what is asked for changes.** It is whole, of one moment, and made beside the one being read, whose place it takes at once, unless the file asks for something else by then. Copies have a service of their own, which looks for those that are due every five minutes.

**Someone's number is forgotten after their data, never before.** It is the only thing that says which rows of a workspace are theirs. Whoever is no longer of a project is marked, taken out each minute, and forgotten when a copy made without them has replaced the one they were in: a copy that fails, or a workspace brought back from a backup meanwhile, leaves nobody behind.

**A project left out of the file is shut, and its numbers are kept until its last day.** It may be a mistake, and a cohort's numbers cannot be drawn again. With a file that cannot be read, projects stay as they were last declared, until their last day; whoever left is taken out, and what is too old, or not the last copy made, is put away all the same.

**Columns are given one by one.** The product lists, for each of nine tables of OMOP, what comes with the table because OMOP wants it filled, what is given when the project names it, and what never is: the day and month of birth, places, professionals, free text, and whatever would number a row of the warehouse. A column that was not given exists, so that no tool misses it, and a constraint of the workspace's own keeps it empty. Rows are given for the people and the days declared and, where a project names codes, for those alone: a study of weights does not get every result.

**Nothing of the warehouse's numbers crosses, nor the order they were given in.** A person's pseudonym in a project is 128 bits drawn by the warehouse's server. People and stays get numbers scattered by a key of the project's own, which stays in the warehouse: they are the same from one copy to the next, are never given again, and do not say who came in after whom. With ranks, two cohorts that gained one person the same night would both have called them by the next number. Any other row is numbered by its place in the copy, after its person's number, its day and its code, and rows alike in all three keep an order of the project's own: **that number changes from one copy to the next**, and a study that goes back to a row names its person, its day and its code.

**Only a cohort grows.** Another project keeps the people it was given the first time, and gets nothing that happened after. What the warehouse corrects is corrected there, and who leaves does not come back, even if the warehouse shows them again before the next copy. A row is of the days a project was given by the day it begins: the end of a stay, or how it ended, comes with it, even when it is later. If the committee allows other people or other days, they are chosen again.

**An account is someone's in one project.** `eds_m_<project>/<member>` reads that project's schema and no other, writes nowhere in it, and cannot change what pgAudit records of it. It makes no large object, which would belong to no project, takes no advisory lock, and has five sessions at most. Someone who works on two projects has two accounts, and opens one at a time. No account reads every project, but the one that copies: the one that makes the others has their rights only while it ends their sessions, once they read nothing any more.

**The file grants access to a project, and the profile access to the workspaces.** `project-member` ([ADR 11](0011-entitlement-profiles.md)) says that someone may enter that zone, and the file says which projects they enter there. The members' door will ask for both.

What ADR 34 said of the rest stands. The warehouse pushes, and the workspaces' host has no way to it. The correspondence stays in the warehouse. R and Python are Debian's, and nothing is fetched for a session. pgAudit is loaded on the workspaces' server alone, since elsewhere it would write rows in the journal.

## What was not chosen

- **Copying only what changed.** The warehouse would have to say what did, for each project and each column. A whole copy of a million rows takes seconds, which `make scale` holds it to, and what it holds does not depend on the one before.
- **One account for each person, and a right for each project.** PostgreSQL gives a session all the rights of its account. A role that one takes and leaves (`set role`) would not do either: pgAudit's settings follow the account that signed in.
- **Recording projects in the database.** The file is read and kept like the rest of what the site decides, and an error shows before a host is touched.
- **Keeping an ended project for its archives.** What a study must keep goes out through the airlock, with its control, and not by a workspace that stays.

## Consequences

- Whoever leaves the warehouse leaves the workspaces with the next pass, which starts every minute, as long as both servers answer. A pass that finds a copy being given waits for it a minute at most, then leaves it to the next one. Backups of the workspaces keep them until they expire, as those of the warehouse do.
- **Two projects about the same people can still be compared by what they hold**: a year of birth, the days and the codes are the same in both. Nothing the platform draws links them. Keeping them apart is why an account sees one project, and what its members undertake.
- Data put away while it is read is destroyed when that query ends, or that transaction, and reachable by no new one. Until then, whoever began to read goes on with the rows they began with, those of someone who left included, as with what they had already written down.
- A project whose file now asks for less keeps what it had until the next copy, which is looked for every five minutes and made in its turn; if copies fail, for seven days at most.
- **The server's catalogue is everybody's to read**, as PostgreSQL has it: a member who looks sees the names of the other projects and of their members, and about how many rows each holds. A site that cannot accept it names its projects and members without meaning. The members' door will say whether each project should have a database of its own.
- A stay or a result that the warehouse destroys, of someone who stays in it, leaves a workspace with the next copy.
- What an administrator adds by hand is theirs to undo. An account let in, even a member's of another project, is said each minute until it no longer is; the data is put away all the same when the project ends. A table added to a workspace goes with the next copy, and nobody is taken out of it before.
- A warehouse brought back from a backup may give a newcomer the number that someone else had for a day: what a cohort's members wrote down meanwhile is to be read again.
- The workspaces' server needs room for a project's data twice while it is copied, and the warehouse's server for sorting its largest table. A run of copies that lasts twelve hours is stopped, and what is left is made by the next.
- A copy reads the warehouse for as long as it takes. When new OMOP tables are ready ([ADR 36](0036-omop-made-apart.md)) it is stopped, and made again by a run that begins within five minutes.
- A project's name has 16 characters at most, and a member's 40: PostgreSQL names an account with 63.
- Nobody signs in to a workspace yet. The accounts are made without a way in, which the members' door will give them. It will have to bound what one session may take of the server, its memory, its disk and its locks, for this service shares them.
- A database made from the product's main branch before this decision is refused by the deployment: its tables have other names. No release made one.
