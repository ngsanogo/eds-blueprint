# EDS Blueprint

An open-source platform for a hospital health-data warehouse (_entrepôt de données de santé_, EDS), built to reach full technical conformance with the CNIL référentiel on health-data warehouses: from the hardened Debian server to the OMOP warehouse, the researchers' workspaces and the export airlock.

A blueprint is a plan precise enough to build from and to inspect against. This one runs: it deploys the platform, then proves, point by point, that what stands is what the plan says.

> **Status: early development.** Nothing here has been reviewed by a data-protection officer, a lawyer or a security auditor. Do not load real patient data. The software can prove what is technical; only the hospital, as data controller, can declare its conformity to the CNIL.

## Compliance as code

The heart of the product is a registry, not the infrastructure: one file per point of the CNIL check-list, under [`compliance/`](compliance/). Each point names the component that owns it, the automated tests that prove its technical part, and the documents only the hospital can supply.

- Continuous integration refuses a change when a proof named by the registry is not green, and refuses a release while a technical point has no test.
- `eds audit` generates the hospital's compliance dossier: the check-list answered point by point, the evidence, and the gaps. Its `index.html` is the whole dossier as one page that opens in any browser, offline, and prints; the same content comes as Markdown, CSV and JSON.
- An auditor or a data-protection officer reads that dossier without reading the code.

## Getting started

Requirements: [mise](https://mise.jdx.dev) (it installs the pinned `uv`, which installs the pinned Python and dependencies).

```bash
mise install          # the toolchain pinned in mise.toml
make check            # lint, types, tests, registry validation
make audit            # write the dossier from the recorded proofs: open build/dossier/index.html
```

The lab needs Docker with Compose (or a compatible engine). It starts the smallest installation format on one machine, five Debian 13 hosts for the seven zones next to a stand-in for the hospital's own services, deploys the platform on it with the same Ansible playbook a site uses, and runs the deployment proofs:

```bash
make lab              # start; install as the hosts' own account; deploy as the lab's administrator,
                      # which takes root away from that account; prove; records build/evidence/lab.json
make lab-deploy       # deploy again, as the lab's administrator, signed in (make lab-sign-in)
make lab-soak         # wait past a lab certificate's life and prove again: renewals happen
make lab-emergency    # sign the lab's administrator an emergency certificate, offline
make audit            # the dossier now also answers what the lab proved
make lab-down         # destroy the lab
```

Lab hosts are containers running systemd: they prove what a host does in its own network namespace, not what needs a kernel of its own.

Administrators reach a site's servers through its bastion, with an SSH certificate the platform's authority signs once they have signed in at the identity provider with their password and a second factor ([ADR 15](docs/adr/0015-administrators-access.md)). A site declares them in its inventory (`eds_blueprint_administrators`); deployment writes each new one's temporary password in `identity_handover_dir`, and their first sign-in replaces it. Their workstation trusts the site's root, then:

```bash
step ssh certificate --sign --issuer administrators --ca-url https://<services host>:8443 \
  --root root_ca.crt <their name> ~/.ssh/id_ed25519.pub     # a browser opens to sign in; 8 hours
ssh -J <their name>@<bastion> <their name>@<server>             # sudo records what they do as root
```

People sign in with the account they hold in the establishment's directory, and a second factor the platform asks them to add the first time ([ADR 17](docs/adr/0017-establishment-directory.md)). The platform only reads the directory, over LDAPS; what a person may do is given on the platform, never by the directory. A site declares it in its inventory (`eds_blueprint_directory`, and `directory` in `eds_blueprint_externals`), hands over the root that signed its certificate (`identity_directory_root`) and the password of the account the platform reads it as (`identity_directory_password_file`), which deployment files in the secrets store. After a start of the `services` host, `unlock.yml` gives it back to the identity provider, as it gives the authority its key's password:

```bash
cd deploy && uv run ansible-playbook --inventory inventories/<site> unlock.yml
```

Every night each host that holds state saves it, encrypted on the host, to the site's storage over SFTP, and keeps two calendar months there ([ADR 16](docs/adr/0016-backups.md)). A site names that storage in its inventory (`backup-storage` in `eds_blueprint_externals`, and its host key in `backup_storage_host_key`), and lets in each host's key, which deployment writes in `backup_handover_dir`. Each host's key and repository password are made in `backup_keys_dir`: keep them apart, like the secrets store's shares, for without them a lost host's backups cannot be read. A restore is rehearsed apart from everything live, with the shares in `secrets_keys_dir`:

```bash
cd deploy && uv run ansible-playbook --inventory inventories/<site> rehearse.yml
```

The `eds` command:

```bash
uv run eds registry check    # validate the registry and the tests it names
uv run eds registry stats    # points by type, phase and proof coverage
uv run eds gate --evidence build/evidence/product.json
uv run eds audit --evidence build/evidence/product.json --out build/dossier
uv run eds audit --evidence … --inventory deploy/inventories/lab --out build/dossier   # with the site's flow matrix and rulesets attached
uv run eds network flows --inventory deploy/inventories/lab   # the flow matrix, as deployed
uv run eds network rules --inventory deploy/inventories/lab --host svc
uv run eds pki root --dir DIR --passphrase-file FILE --site NAME   # a site's root authority, kept by its administrators
uv run eds pki emergency --dir DIR --passphrase-file FILE --inventory … --name NAME --public-key KEY.pub   # an hour's way in when the authority cannot sign
uv run eds administration access --inventory deploy/inventories/lab   # who may administer the servers, and how they get in
```

## Layout

| Path          | What                                                                       |
| ------------- | -------------------------------------------------------------------------- |
| `compliance/` | The registry: check-list points, components, and how each point is proven  |
| `src/eds/`    | The `eds` command and the platform's own services                          |
| `deploy/`     | The Ansible playbook and roles that install the platform on a site         |
| `lab/`        | A whole installation on one machine, to deploy on and prove against        |
| `tests/`      | Tests; those named by the registry are the proofs                          |
| `docs/`       | Architecture and decision records ([`docs/adr/`](docs/adr/))               |

## Roadmap

| Phase | Content                                                                           |
| ----- | --------------------------------------------------------------------------------- |
| 0     | Framing: the complete registry, architecture decisions                            |
| 1     | Base: hardening, network, PKI, secrets, identity, bastion, logs, backups          |
| 2     | Warehouse: OMOP CDM 5.4, nominative zone, pseudonymisation, intake, retention      |
| 3     | Workspaces: one sealed space per project, minimised extraction, activity tracing  |
| 4     | Export airlock: automatic anonymity checks, human validation, quarantine          |
| 5     | Portal: project requests, committee opinions, entitlements, transparency, rights  |
| 6     | Documentary kit: templates for the documents the hospital must produce            |
| 7     | Pilot in a hospital, external penetration test                                    |

Out of scope for the first version: free text, imaging, genetics and geolocation.

## Licence

Licensed under the [MIT License](LICENSE). Copyright (c) 2026 Issa Sanogo.

## Contributing and security

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Report a vulnerability as described in [`SECURITY.md`](SECURITY.md), never in a public issue.
