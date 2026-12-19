# 41. Two pairs of zones may share a host, and no other

Status: accepted; supersedes the list of zones kept apart in [ADR 2](0002-seven-zones.md)

## Context

A small hospital places several zones on one host. ADR 2 says which zones never share one: a list of five rules, made before most zones held anything. Whatever it does not name is allowed, and what a zone's host holds has grown since: the intake's carries the keys that make pseudonyms and the certificate that loads the warehouse ([ADR 24](0024-intake-service.md)), the services' signs every certificate ([ADR 8](0008-internal-pki.md)) and keeps the traces ([ADR 9](0009-traces.md)), the workspaces' will run what members write ([ADR 38](0038-projects.md)). ADR 2 concludes that the smallest site has five hosts, which its list does not give.

## Decision

**The list says what may be, not what may not.** Two pairs may share a host:

- `intake` and `nominative`: the first makes pseudonyms of what the second keeps, and reaches it every minute;
- `workspaces` and `airlock`: the second is the way out of the first, and reads nothing else.

Every other two are apart, whatever the size of the site. A host that carries two of them is refused before anything is installed, as before.

The smallest site is therefore five hosts: `admin`; `services`; `intake` with `nominative`; `warehouse`; `workspaces` with `airlock`. That is the format the lab deploys and proves.

## What was not chosen

- **Adding the missing pairs to the list.** The next zone, or the next service on one, would be allowed beside all the others until someone thought of it.
- **One zone for each host, always.** Seven hosts and their upkeep, for two separations that a small hospital's team would not hold: whoever administers one administers the other.

## Consequences

- An inventory that put other zones together is refused by the next deployment: the zone that was beside another is given a host of its own. What it held is brought there by hand, from the backup of the host that carried both, with that host's key to its backups, which the administrators keep ([ADR 16](0016-backups.md)): no playbook does it.
- On the smallest site, the keys that make pseudonyms and the table that says who is behind them are on one host ([ADR 21](0021-pseudonyms.md)): whoever is root there reads every identity. A site that has the hosts keeps the two apart.
- A host carries one database at most, which the roles that install and save it rely on.
- A new zone shares with nobody until this decision is changed.
