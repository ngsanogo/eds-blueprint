# 33. The hospital's data-protection officer is told of each medical emergency

Status: accepted; goes on from [ADR 29](0029-requests.md) and [ADR 30](0030-reidentification-door.md)

## Context

A medical emergency may need to know who is behind a pseudonym (SEC-REI-3). It goes through the restricted team's door like any request: a purpose, a reference, two people. What sets it apart is that it cannot wait for anyone who would have an opinion on it, the data-protection officer first. The register and the trace store keep it, but an officer who has to ask for them learns of it weeks later.

## Decision

**The officer is written to, by mail, for each medical emergency a second person accepted.** Mail is what an officer reads, on a day nobody planned, without an account on the platform.

**What is to be said is written down by the decision, not by the consultation.** Nobody can open an identity before the decision is there, and whoever opens one cannot take that back. An emergency accepted and never opened is told too: the message says that identities may be looked up, not that they were.

**The message says who asked, who accepted, when, under which reference, how many people, and until when.** The platform adds neither an identity nor a pseudonym: a mailbox is kept, copied and forwarded out of the platform's reach. The reference is what someone typed. The form asks for no name; the form and the database refuse one that holds a pseudonym, one recorded before that rule is sent without it, and nothing can recognise a name. To know more, the officer asks the team, with the request's number.

**The identity does not wait for the mail.** A relay that is down must not keep a patient's name from whoever treats them. The message is offered to the relay within the minute, and again every minute until it takes it, even once the request is closed. One message that the relay refuses for good, or hangs up on, keeps none of the others waiting: each goes over a connection of its own. The request's page says when the relay took the message, or that the officer is not told yet, and asks the team to tell them by its own means.

**The register says the message is gone, then it is sent, then the register is kept.** In the other order, a register that cannot be written any more would have the same message sent every minute.

**The host where requests are answered sends it, through the hospital's own relay.** That host signs in to the requests' database already, as the account that loads deposits, which now reads what is left to say, besides what [ADR 31](0031-rights.md) and [ADR 32](0032-recontact.md) have it do. The flow is declared, and encrypted: TLS from the first byte or `STARTTLS`, under the suites of the platform's policy, with a certificate checked against the root the site names. A relay that offers no encryption is told nothing.

**The relay knows the platform by its host's address, and by its certificate if it asks for it.** Every server of a hospital writes to its relay by its address. A relay set up to ask for a certificate is shown the host's, which the platform's authority signed. The platform cannot make a relay ask: for SEC-AUT-3, that flow is not authenticated both ways until the hospital does, and neither is the one to its directory, which takes a password ([ADR 17](0017-establishment-directory.md)). The registry says that point is delivered in part.

**A site says who its officer is before anything is deployed, and the relay is asked whether it would take the message.** An address that is not one is refused before any host is touched. An address the relay refuses, or a closed relay, stops the deployment, and not the first emergency. The question stops where a message would begin: nothing is sent.

## What was not chosen

- **Letting one person act alone in an emergency, and telling the officer after.** [ADR 29](0029-requests.md) says why two.
- **Opening the identity once the message is gone.** A safeguard that fails with the mail would be taken away the first night it did.
- **Telling the officer of every request.** A message a day about what is expected hides the one that is not.
- **A password for the relay.** It would be one more secret to keep and renew, for a relay that knows the hospital's servers by their address. A site whose relay takes nothing without one cannot be served, and will say so.
- **Leaving the reference out of the message.** It is what tells the officer, without calling anyone, which of the hospital's files to open.
- **An acknowledgement.** The platform knows that the relay took the message, and not that it was read, nor even that the mailbox exists: a relay may take any address, and return the message later. The page says what is known.

## Consequences

- **Every site declares a mail relay** (`mail-relay` in `eds_blueprint_externals`) **and its officer** (`eds_blueprint_officer`). An inventory without them is refused before any host is touched.
- A misspelt mailbox that the relay takes is found by a drill, and by whoever reads what comes back to `sender`. The establishment owes both.
- A message may be sent twice when the register could not be kept once the relay had taken it: the host stopped, or its database went away. Both bear the same identifier.
- A message that the relay never answers holds the service for ten minutes, the time a relay may need to look at one. An emergency accepted meanwhile is told after that, and not within the minute.
- **The intake zone's host has a way out, through a relay that trusts its address.** The rule opens it to the host and not to one account, so the door, which runs there, could use it too. In the smallest format that host also keeps the table of correspondence. A site should have its relay take mail from that address for the officer alone.
- The officer's address is in the host's settings, which root and the sending account read. When the officer changes, the inventory does, and the site is deployed again: a shared mailbox spares it.
- A relay that stops taking messages shows in `journalctl -u eds-blueprint-officer`, as a failed unit, and on the request's page.
- A site that holds real patients cannot prove by itself that the message arrives: the proof makes up an emergency, and a real officer would be told of it. There the dossier leaves the point to be established, whatever a drill showed, as it does for 9.2 and SEC-REI-1: the establishment answers it from its own drill.
- What the establishment owes is the procedure around it: who may call an emergency, how two members of the team are reached at night, and what the officer does with the message.
