# 6. Filtering derives from one flow matrix

Status: accepted

## Context

The référentiel asks that the warehouse's flows be separated from the rest of the information system and limited to identified, authorised machines. Firewall rules written host by host drift: nobody can say, a year later, why a port is open, and an auditor has to read every ruleset to learn what the platform lets through.

## Decision

- **One matrix.** `src/eds/network/flows.yaml` lists every flow the platform needs: source, destination, protocol, port, purpose. A party is a zone, every host of the platform, or a named party outside it (administrators' workstations, the hospital's resolvers, time servers and package mirror). A flow that is not in the matrix does not exist; adding one is a reviewed change to that file.
- **One description of the site.** The Ansible inventory says which host carries which zones (a group per zone), each host's address on the platform's network (`eds_blueprint_address`) and the addresses of the outside parties (`eds_blueprint_externals`). An inventory that puts two zones on one host against [ADR 41](0041-zones-on-a-host.md), leaves a zone empty or lets an outside party cover a platform host is refused before anything is deployed.
- **Generated rules, default deny both ways.** Each host's nftables configuration is generated from the matrix and the inventory, never edited: input, forward and output drop by default, and the only accepted flows are the declared ones, one rule per peer, each carrying the flow's name. Filtering what a host sends, not only what it receives, is what keeps a data zone from reaching the Internet or a zone it has no business with.
- **Its own table.** The platform loads and replaces one table, `inet eds_blueprint`, atomically. It never flushes the whole ruleset: other tables (a container engine's, for instance) are not its to remove, and they cannot reopen what this one drops.
- **Administration through the bastion.** Administrators reach the `admin` zone, and the `admin` zone reaches every host over SSH. No other host accepts SSH from anywhere.
- **Three readers, one derivation.** The same code renders the ruleset a host loads, the flow table of the compliance dossier (`eds network flows`) and the expectations of the deployment proofs, so what is enforced, what is documented and what is tested cannot disagree.

Loading a default-deny ruleset from an SSH session has one trap, handled by the deployment: a connection opened before the kernel tracked connections is not "established" for the new rules and freezes. Tracking is started first, and the ruleset is loaded from a connection opened after it.

## Proofs

- Product: every `accept` of every generated ruleset is traced back to a declared flow.
- Deployment, on the site itself: each host's loaded table is, rule for rule, the generated one and comes back at boot; every declared TCP flow that starts on a host gets through; every undeclared port between two hosts is silent; a machine outside the platform reaches no host; no host reaches the Internet where a machine beside it does. Note, 2026-12-11: that last proof tries the Internet addresses the run is given (`--internet-target`): it shows that no host reaches those, while a machine beside the platform does, and it is skipped when the run is given no address or no such machine. It does not try every address.

## Consequences

- Every later component declares its flows in the matrix before it can talk; the matrix grows with the platform and stays its complete network description.
- Addresses are literal in the inventory. A site that renumbers a host redeploys the filtering of every host that talks to it.
- Hosts sit on a network where they reach each other directly; what a site's own routers and firewalls filter between its segments comes on top and is outside the platform's proofs.
- The deployment proofs tell an open TCP port from a dropped packet. UDP flows, and flows that start outside the platform, are proven by the loaded rules, not by traffic.
