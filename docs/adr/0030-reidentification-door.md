# 30. The restricted team works at a door of its own, in the intake zone

Status: accepted; opens the rule of [ADR 29](0029-requests.md) to the people it is for

## Context

[ADR 29](0029-requests.md) wrote who may look an identity up, and how: one person records a request, another accepts it, the first opens it. The database of the nominative zone holds that rule. Nobody could follow it on a site: no screen recorded a request, and the account the team is to use signed in from nowhere.

The référentiel wants this kept to a small team (SEC-REI-4), behind strong authentication (SEC-AUT-1.1), for the purposes it lists and no other (5.5, 6.2).

Two things decide where such a service can run. It needs the keys of the table of correspondence, and those must not come to the host of that table ([ADR 21](0021-pseudonyms.md)): whoever held both would hold every identity. And the account that files identities must not be the one that reads them back.

## Decision

**A service of the product, on the intake zone's host**, where the keys already are. It is made of pages, in French, without a script: record a request, decide on a colleague's, open one's own. It is the product's own code, run by Debian's Python with Debian's libraries ([ADR 23](0023-zone-databases.md)), under a system account that does nothing else on that host.

**People come in through the identity provider, and nowhere else.** The service sees neither password nor code. It takes the provider's word for who someone is, checks that it was given for a question it asked itself, by someone who typed both factors less than fifteen minutes before, and lets in who holds the profile `reidentification`. The others are told so and turned away. Who acts is always the person the provider named: no page asks for a name.

**A session is short.** It ends after fifteen minutes without a page, an hour in any case, and when the service stops. Signing out closes the provider's session too.

**The service has a certificate of its own.** The database lets a certificate in as one account. With the host's, the service that files identities could have read them, and the door could have written some. The database therefore opens `eds_pseudonymisation` to the host's certificate, `eds_reidentification` to the door's, and neither to the other.

**It reads a copy of the keys, in memory, that it cannot change.** After a start of the host it waits for them, like everything that needs the secrets store: `unlock.yml` hands them over, then opens the door. A renewal of the keys ([ADR 28](0028-renewed-keys.md)) puts the new ones there, and the next page uses them.

**One caller does not keep the others out.** A connection comes in within ten seconds, says what it wants within ten more and takes its answer as it comes. One address, or one network of IPv6, holds a fifth of the connections the service takes at once: a workstation that comes in two hundred times and says nothing does not close the door on an emergency.

**The journal is told who came in, who was turned away and what failed**, never an identity, a number or a pseudonym. What is looked up is written by the database, as before.

## What was not chosen

- **A door in the nominative zone**, as the profile's zone had it until now. The keys would have had to be there.
- **A door in the services zone, or in the portal to come.** The keys would have travelled to a zone that keeps no patient data, and the portal is where everyone goes.
- **A command on the host, over the bastion.** Administrators use the bastion, and they are not the team; a person would have held the rights of the account.
- **A secret shared with the provider.** It would be one more to file and to renew. The code a browser brings back opens nothing without what the service drew for that very sign-in (PKCE).
- **The host's certificate and a password for the team's account**: a password in a file, for what a certificate does better.

## Consequences

- The flow matrix gains two flows: from people's workstations to the intake zone, and from there to the identity provider. The profile `reidentification` opens the zone `intake`.
- **The intake zone's host now answers people's browsers.** It already answered the sources. What the door's account can reach there is its certificate, its keys and its settings; what the sources deposit is out of its reach.
- Whoever holds that account and the keys can pass for two people, as [ADR 29](0029-requests.md) says. The account belongs to a service that reads nothing it is not asked to, runs no other program, and writes nowhere.
- Someone who leaves, or whose profile is withdrawn, may still work in a session already open: an hour at most.
- Root on the intake zone's host reads the keys, as before, and the door's certificate. It is reached through the bastion, in recorded sessions.
- **The certificate bears the names browsers reach the door by: the host's address, and its name unless the site gives another.** Where the collector of traces and the store of administrators' sessions know a caller by its host, whoever holds the door's key can pass for that host, and send them what it did not do. They open nothing to a caller. A name of its own takes the host's out of the certificate, and not its address, which the store of sessions takes as well.
- The address of the service says to anyone who may reach it whether it runs and whether it reaches its database, as its operator and the deployment need.
- **A workstation that opens a thousand connections and never starts TLS does shut the door, for as long as it goes on**: the service gives each up after ten seconds, and counts by address those that came in alone. The host's filtering lets a whole network in, and does not count either; the hospital's network stops it, as for its other servers.
- Someone's number is asked for among those of the sources a site declares. A source whose data are still there stays in the catalogue, so that its patients can be found. Note, 2026-12-12: since [ADR 31](0031-rights.md), those the table of correspondence still holds are offered too.
- The name the team types is the host's, unless the site gives another (`reidentification_name`), which its name servers must then know. Browsers must trust the site's root, as for the identity provider.
- One server holds the sessions: restarting it signs everyone out.
- **The proofs leave requests in the register**, recorded by made-up people named `proof-…`: nothing is ever erased from it. Where no made-up patient was deposited, they look up a pseudonym that nobody has.
- The data-protection officer is not told of an emergency yet (SEC-REI-3), and the warehouse is not asked for someone's data by their pseudonym (SEC-REI-1). Note, 2026-12-12: it is since [ADR 31](0031-rights.md), by another service than this one; and the officer is written to since [ADR 33](0033-emergency-alert.md).
