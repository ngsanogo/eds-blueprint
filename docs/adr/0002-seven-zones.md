# 2. Seven sealed zones

Status: accepted

## Context

The référentiel separates what it protects: identifying data from pseudonymised data (different keys, different accounts), the warehouse from the researchers' workspaces, the workspaces from each other, the traces from those they trace, and every export from the data it comes from. Hospitals range from a few servers to a university hospital's datacentre.

## Decision

The platform is seven zones. A zone is a set of hosts with its own network segment, its own disk-encryption key and its own filtering rules; a flow between two zones exists only if the flow matrix declares it.

| Zone         | Role                                                                    |
| ------------ | ----------------------------------------------------------------------- |
| `admin`      | Bastion: the only entry point for administrators, sessions recorded     |
| `services`   | Identity and second factor, internal PKI, secrets, trace collection     |
| `intake`     | Deposit of extractions, validation, pseudonymisation, transit purge     |
| `nominative` | Identities and the correspondence table, with their own keys            |
| `warehouse`  | PostgreSQL, OMOP CDM 5.4, pseudonymised data only                       |
| `workspaces` | One sealed space per project, re-pseudonymised data, no Internet        |
| `airlock`    | The only way out: anonymity checks, validation, quarantine              |

A small hospital may place several zones on one host, a large one may spread a zone over several. Whatever the format, these never share a host:

- `nominative` and `warehouse` (identifying and pseudonymised data);
- `warehouse` and `workspaces` (the warehouse stays out of researchers' reach);
- `intake` and `warehouse` (data is pseudonymised before it enters);
- `admin` and any zone that holds data (the bastion is only a gate);
- `services` and `workspaces` (traces stay out of reach of those they trace).

The smallest supported format is therefore five hosts: `admin`; `services`; `intake` with `nominative`; `warehouse`; `workspaces` with `airlock`.

## Consequences

- The inventory assigns hosts to zones; a format that breaks a rule above is refused before anything is installed.
- Identities and the correspondence table live outside the OMOP schema: "100 % OMOP" describes the `warehouse` zone.
- Each zone's key is distinct, so losing one host's disk exposes one zone.
- The hospital provides blank Debian hosts and network segments; the platform configures everything on them.
