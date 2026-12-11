## Summary

-

## Checklist

CI checks lint, types, tests, the compliance registry and gate, workflow
lint, secret scan, and commit messages. Check what it cannot:

- [ ] New behaviour has a test with an accepted and a refused case (or this is docs / ADR only)
- [ ] A behaviour that answers a check-list point names its test under `compliance/`
- [ ] A contract change (data model, security, zones, licence) has an ADR
- [ ] No secrets, credentials, real patient data, or real hospital names in the diff
- [ ] New runtime dependency has a reason the standard library cannot meet, and an OSI-approved licence compatible with MIT

## How to verify

- [ ] `make check`
- [ ] `make secrets`
- [ ] Lab proofs when the change touches deployment or a compliance point that needs them (`make lab` / `make lab-prove`)

## License

- [ ] This change is MIT, or another OSI-approved license compatible with it.

## Test plan

- [ ]
