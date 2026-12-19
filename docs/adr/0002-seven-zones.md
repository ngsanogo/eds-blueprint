# 2. Seven sealed zones

Status: accepted; partly implemented (see the notes of 2026-12-11); which zones may share a host is said by [ADR 41](0041-zones-on-a-host.md)

## Context

The référentiel separates what it protects: identifying data from pseudonymised data (different keys, different accounts), the warehouse from the researchers' workspaces, the workspaces from each other, the traces from those they trace, and every export from the data it comes from. Hospitals range from a few servers to a university hospital's datacentre.

## Decision

The platform is seven zones. A zone is a set of hosts with its own network segment, its own disk-encryption key and its own filtering rules; a flow between two zones exists only if the flow matrix declares it.

Note, 2026-12-11: zones, each host's filtering and the flow matrix are implemented ([ADR 6](0006-flow-matrix.md)). A disk-encryption key per zone is planned: no role encrypts a disk yet. Network segments are the site's to provide; between zones, what the platform enforces is each host's filtering.

| Zone         | Role                                                                    |
| ------------ | ----------------------------------------------------------------------- |
| `admin`      | Bastion: the only entry point for administrators, sessions recorded     |
| `services`   | Identity and second factor, internal PKI, secrets, trace collection     |
| `intake`     | Deposit of extractions, validation, pseudonymisation, transit purge     |
| `nominative` | Identities and the correspondence table, with their own keys            |
| `warehouse`  | PostgreSQL, OMOP CDM 5.4, pseudonymised data only                       |
| `workspaces` | One sealed space per project, re-pseudonymised data, no Internet        |
| `airlock`    | The only way out: anonymity checks, validation, quarantine              |

Note, 2026-12-11: the table describes the target, not what is delivered. The roles under `deploy/` deliver the `admin` and `services` zones as described. The five other zones exist as inventory groups, with their hosts' filtering, certificates, traces and administrators' access. What they are to hold is planned and not built: intake and pseudonymisation, the correspondence table, a PostgreSQL warehouse in OMOP CDM 5.4, the workspaces, the airlock.

Note, 2026-12-12: pseudonymisation and the table of correspondence are written ([ADR 21](0021-pseudonyms.md)). So are the warehouse's tables and its loading ([ADR 22](0022-warehouse.md)). Each zone's database is installed on its own server ([ADR 23](0023-zone-databases.md)); no service of the intake zone fills them yet. A project has its own schema on the workspaces' host ([ADR 38](0038-projects.md)). The airlock is still not built.

A small hospital may place several zones on one host, a large one may spread a zone over several. Whatever the format, these never share a host:

- `nominative` and `warehouse` (identifying and pseudonymised data);
- `warehouse` and `workspaces` (the warehouse stays out of researchers' reach);
- `intake` and `warehouse` (data is pseudonymised before it enters);
- `admin` and any zone that holds data (the bastion is only a gate);
- `services` and `workspaces` (traces stay out of reach of those they trace).

The smallest supported format is therefore five hosts: `admin`; `services`; `intake` with `nominative`; `warehouse`; `workspaces` with `airlock`.

## Consequences

- The inventory assigns hosts to zones; a format that breaks a rule above is refused before anything is installed.
- Identities and the correspondence table will live outside the OMOP schema: "100 % OMOP" will describe the `warehouse` zone.
- Each zone's key will be distinct, so that losing one host's disk exposes one zone.
- The hospital provides blank Debian hosts and network segments; the platform configures everything on them.

Note, 2026-12-11: the two consequences about the OMOP schema and the zones' keys were in the present tense; neither is built, and they now say so.
