# EDS Blueprint

An open-source project that builds, piece by piece, a platform for a hospital health-data warehouse (_entrepôt de données de santé_, EDS). It aims at the technical points of the CNIL's référentiel on health-data warehouses, and keeps that aim honest with a registry: one file per point of the CNIL's check-list, which says what is delivered and proven by a test, and what is only planned.

A blueprint is a plan precise enough to build from and to inspect against. This one is being built. What stands today is the base of the platform, and the way from a source's files to the warehouse.

> **Status: early development.** Version 0.1.0 is a first development snapshot. No file can leave through the export airlock yet: see [what is delivered and what is planned](#what-is-delivered-and-what-is-planned). Nothing here has been reviewed by a data-protection officer, a lawyer or a security auditor. Do not load real patient data. The software can prove what is technical; only the hospital, as data controller, can declare its conformity to the CNIL.

> **Independence.** EDS Blueprint is an independent project. It is neither issued, reviewed nor endorsed by the CNIL, by ANSSI or by any other public body. The référentiel and its check-list are the CNIL's: their official wording prevails over the registry's restatements of it ([`compliance/README.md`](compliance/README.md)). The names of third-party software belong to their owners.

## What is delivered and what is planned

Delivered, in this repository today:

- **The registry and its gate**: the 116 points of the check-list under [`compliance/`](compliance/), each with its state, its proofs and what only the hospital can supply; `eds registry check` validates it and `eds gate` refuses a change whose proofs are not green.
- **The dossier generator**: `eds audit` answers the check-list point by point from the recorded proofs and a site's declarations.
- **Fifteen Ansible roles** under [`deploy/roles/`](deploy/roles/). The deployment proofs under [`tests/deployment/`](tests/deployment/) check, on an installation, what they install:
  - `filtering`: a default-deny firewall on every host, generated from a declared flow matrix;
  - `software`: what does not come from Debian, installed from a lock of versions and checksums;
  - `pki`: the site's internal authority, TLS between hosts, certificates that renew themselves;
  - `secrets`: a secrets store that only its administrators' key shares open;
  - `traces`: every host's journal collected in one store, kept for a bounded time, and reviewed every month by a program that selects what a person must read;
  - `identity`: sign-in with a password and a second factor, reading the establishment's directory;
  - `database`: the databases of the nominative zone, of the warehouse and of the workspaces, each on its own server, and the identity provider's;
  - `vocabulary`: what the codes of the warehouse mean, from the two files a site gives;
  - `completeness`: every week, what each source's extraction is missing;
  - `intake`: the door where each source deposits its files, and the service that checks, pseudonymises and loads them;
  - `reidentification`: the pages where the restricted team records a request, has a colleague accept it and looks identities up, behind the identity provider; and what does in the warehouse what its requests ask for;
  - `officer`: what writes to the hospital's data-protection officer when a medical emergency is accepted;
  - `workspaces`: R and Python from Debian, and what keeps each workspace to the projects the site declares: the warehouse pushes a copy every night, and shuts out every minute whoever is no longer to be there;
  - `backup`: nightly backups encrypted on the host, and a restore rehearsed apart;
  - `administration`: a bastion, SSH certificates for named administrators, recorded root sessions.
- **The deposit format** of the warehouse: a closed data dictionary drawn from the [common core of French hospital warehouses](docs/adr/0020-deposit-format.md), and `eds intake check`, which refuses whatever it does not declare. The same check runs on a site, on every deposit.
- **Pseudonymisation**: an accepted deposit parted in two, identities sealed in a [table of correspondence](docs/adr/0021-pseudonyms.md) and rows that bear pseudonyms drawn at random.
- **Oppositions**: a patient who opposes, by any means and before any source speaks of them, is [kept out of the warehouse](docs/adr/0026-oppositions.md) at every load, and taken out of it if they were there.
- **People's rights**: whoever asks gets [a copy of everything the warehouse holds about them](docs/adr/0031-rights.md), leaves it, or stays there and is used no more, once two people of the restricted team saw the request.
- **Whom a study writes to**: the restricted team [describes people by medical criteria](docs/adr/0032-recontact.md), the warehouse finds them, and a second person accepts before anyone reads who they are.
- **Emergencies**: an accepted medical emergency opens an identity at once, and [the hospital's data-protection officer is written to](docs/adr/0033-emergency-alert.md), through its own mail relay, within the minute.
- **Retention**: every night, what was collected longer ago than the site keeps it, twenty years at most, is [destroyed in both zones](docs/adr/0027-retention.md), with the identity of whoever has nothing left.
- **The warehouse's tables and their loading**: [OMOP CDM 5.4](docs/adr/0022-warehouse.md), where every field that could name someone is held empty by the database, worked out from the deposits it keeps beside. The product brings no OMOP vocabulary: a site obtains its own, and deploying applies it, with what the site maps itself.
- **A project's workspace**: [its own schema, its own accounts and its own pseudonyms](docs/adr/0038-projects.md), with the columns that come with each table, those it named and no other, for as long as the opinion the site recorded allows. Whoever leaves the warehouse leaves it too. The correspondence stays in the warehouse.
- **The rule of the airlock**: [a table leaves a workspace](docs/adr/0037-airlock.md) once the database has checked it and someone other than whoever asked has accepted it. What looks like an identifier, a table for which no column of counts was named, or a count from 1 to 10 in a named one put it in quarantine. The pages are planned: no file leaves yet.
- **The lab**: the smallest installation on one machine, in containers, to deploy on and prove against.

Planned, and not in the repository yet: the hardened base system (operating-system hardening, volume encryption, system audit), the pages a project member opens, the pages of the airlock, the portal and the documentary kit. The [roadmap](#roadmap) gives the order. Also missing today: nothing automated watches the versions in the software lock for vulnerabilities (they are raised by hand), no software bill of materials is produced, and no workflow builds a release.

What the registry says of the 116 points today:

<!-- registry-coverage:start -->
| Type of point | Points | Delivered | Partly delivered | Planned | Site alone |
| --- | ---: | ---: | ---: | ---: | ---: |
| Technical | 42 | 29 | 12 | 1 | 0 |
| Mixed | 33 | 17 | 7 | 9 | 0 |
| Organisational | 41 | 0 | 0 | 0 | 41 |
| **Total** | **116** | **46** | **19** | **10** | **41** |

The registry names 275 proofs: 238 name a test, 37 wait for theirs.
<!-- registry-coverage:end -->

- **Delivered**: every proof the point names has a test. **Partly delivered**: some proofs have a test, the others wait for theirs. **Planned**: no proof has a test; what the registry says of the point is an intention. **Site alone**: nothing for the platform to prove; the hospital establishes the point with its own documents.
- "Delivered" says that the tests exist, not that a site passes them: a point is answered "Vrai" for a site only when its proofs have run green on that site's own installation, and, for a mixed point, when the hospital has attested its part.
- These figures are the registry's own: `uv run eds registry stats --markdown` prints the table, and `make check` fails when this page shows anything else.

## Compliance as code

The heart of the product is a registry, not the infrastructure: one file per point of the CNIL check-list, under [`compliance/`](compliance/). Each point names the component that owns it, the automated tests that prove its technical part, and the documents only the hospital can supply. Each point also carries its state, checked against its proofs when the registry loads: what is delivered is written in the present tense and rests on tests; what is planned is written apart, in the future tense.

- Continuous integration refuses a change when a proof the registry names, and that has a test, is not green: the product proofs on every change, the deployment proofs on the container lab. A proof that has no test yet does not stop a change; its point stays planned.
- A stricter gate exists, `eds gate --release`, which also refuses any technical or mixed point left with a proof that has no test. No workflow calls it yet, and it would refuse today's tree: 0.1.0 is a development snapshot, not a release that passed that gate.
- `eds audit` writes a dossier: the check-list answered point by point, the evidence, and the gaps. Its `index.html` is the whole dossier as one page that opens in any browser, offline, and prints; the same content comes as Markdown, CSV and JSON. The dossier reports what the proofs and the hospital's declarations establish. It declares no conformity, and every file of it says so.
- Evidence says what it observed: the product's code, the container lab, or a site's own installation. A dossier built from the lab's evidence is a demonstration: every file says that it describes the lab and no establishment, and an answer that rests on a proof run on the lab reads "Vrai (lab)", never "Vrai".
- An auditor or a data-protection officer reads that dossier without reading the code.

[How the platform is built today](docs/architecture.md) says, on one page, what runs where, what goes between the zones, who comes in and which keys there are. The reasons are in the [decisions](docs/adr/).

## Getting started

Requirements: [mise](https://mise.jdx.dev) (it installs the pinned `uv`, which installs the pinned Python and dependencies), and Docker with Compose or a compatible engine, for the PostgreSQL server the tests start.

```bash
mise install          # the toolchain pinned in mise.toml
make check            # lint, types, tests, registry validation
make audit            # write the dossier from the recorded proofs: open build/dossier/index.html
```

The lab starts the smallest installation format on one machine, five Debian 13 hosts for the seven zones next to a stand-in for the hospital's own services, deploys the platform on it with the same Ansible playbook a site uses, and runs the deployment proofs:

```bash
make lab              # start; install as the hosts' own account; deploy as the lab's administrator,
                      # which takes root away from that account; prove; records build/evidence/lab.json
make lab-deploy       # deploy again, as the lab's administrator, signed in (make lab-sign-in)
make lab-soak         # wait past a lab certificate's life and prove again: renewals happen
make lab-emergency    # sign the lab's administrator an emergency certificate, offline
make audit            # a demonstration dossier: what the lab proved, marked "(lab)"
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

The two keys of the table of correspondence are drawn at the first deployment and kept in the secrets store. When someone who could read them leaves, or as often as the site's procedure says, new ones take their place and nobody loses their pseudonym ([ADR 28](docs/adr/0028-renewed-keys.md)). The same command takes up a renewal that was cut short, and is to be run after the nominative zone was restored from a backup older than the last one. It needs the shares in `secrets_keys_dir`, for the secrets store is copied and saved before its new keys are used:

```bash
cd deploy && uv run ansible-playbook --inventory inventories/<site> renew.yml
```

Who is behind a pseudonym, or which pseudonym a patient was given, is looked up by a small team at `https://<intake host>`, and by nobody else ([ADR 30](docs/adr/0030-reidentification-door.md)). One of them records a request, with its purpose and the reference the hospital files it under; another accepts it; the first then opens it, for a week. The team is whoever holds the profile `reidentification` at the identity provider: two people at least. A site says where their browsers come from (`workstations` in `eds_blueprint_externals`) and may give the door another name than its host's (`reidentification_name`). After a start of the intake zone's host, `unlock.yml` opens it again.

That is also where people who exercise their rights are answered ([ADR 31](docs/adr/0031-rights.md)). The request says whether someone wants a copy of their data, to leave the warehouse, or to have the use of their data restricted or allowed again, and since when the hospital has had it: the answer is due a month later, and eight days later for a copy (`reidentification_copy_within_days`, for the data-protection officer to settle). Once it is accepted, whoever recorded it looks up whom it names, then has it carried out. The copy is ready within minutes, a file in French to print or to hand over; whoever leaves is erased from both zones and written down as opposing, so that no deposit brings them back unless a source says one day that they no longer oppose; whoever is restricted is kept, and no study sees them. Restricted data still go when their time is over, when their source replaces them, or when the site withdraws their table: look at the restrictions before withdrawing one. `journalctl -u eds-blueprint-rights` says what was done, without a name.

A nominative zone brought back from a backup has lost what people asked since. Bring the warehouse back from the same night, or it holds people nobody can find any more; run `renew.yml` if the keys were renewed since; have the sources deposit again; and have the team record again the requests to leave or on the use of data made since that night: the trace store lists them (`rights exercised`). When the warehouse alone remembers them, the night's run (`eds-blueprint-intake-retention`) fails until the register holds as many again.

For a study, or to warn of a danger, the request may describe people instead of naming them ([ADR 32](docs/adr/0032-recontact.md)): the codes of a diagnosis, an act or a drug, or a result, and since when. Within minutes the page tells a colleague how many people of the warehouse are concerned, and which codes it does not know. Whoever recorded the request learns it once the colleague has accepted, and not before: a count answers any question about one person, once the criteria are narrow enough. They then read what it takes to write to them, or take it as a spreadsheet; the address is in the hospital's own records, and so is whether someone died. `journalctl -u eds-blueprint-selection` says which requests were looked for, and which search lasted too long.

A medical emergency is a request like the others, and the hospital's data-protection officer is written to as soon as it is accepted ([ADR 33](docs/adr/0033-emergency-alert.md)). The message gives the request's number, its reference and who accepted it, and the platform adds neither a name nor a pseudonym. A site says which relay takes its mail (`mail-relay` in `eds_blueprint_externals`, with its port) and who writes to whom: `eds_blueprint_officer: {address: …, sender: …, relay: <the name on its certificate>, encryption: starttls}`, or `tls`. `officer_relay_root` names the root that signed the relay's certificate, when Debian does not trust it. Deployment asks the relay whether it would take such a message, sends none, and stops if it would not. A relay that asks who writes is shown the host's certificate, which the platform's authority signed; have it take mail from that address for the officer alone. `sender` is a mailbox someone reads: a message the relay took and could not deliver comes back there, and the platform does not know. Before relying on it, record an emergency for a pseudonym nobody has, have it accepted, and check that the officer received it. When the page says that the officer was not told, the team tells them by the hospital's own means. `journalctl -u eds-blueprint-officer` says what was sent, and why a message waits; a relay that hangs up may be refusing the host's certificate.

The nominative zone and the warehouse each keep a PostgreSQL database on the first host of their zone ([ADR 23](docs/adr/0023-zone-databases.md)), which a certificate opens, as one account, and no password does. A site whose server has the memory for it says so to PostgreSQL in its inventory, for that host: `database_settings: {shared_buffers: 16GB, work_mem: 128MB}`.

Each source of the warehouse deposits its files over SFTP, in a folder of its own on the intake zone's host, and reads there what became of them ([ADR 24](docs/adr/0024-intake-service.md)). A site declares its sources in a catalogue its committee validates (`eds intake sources` checks it, `intake_sources` names it), hands over each one's public key as `<source>.pub` (`intake_keys_dir`), and gives their addresses (`source-systems` in `eds_blueprint_externals`). `eds intake dictionary` prints what a source's team needs to write a deposit and send it. Until a source is declared, the door lets nobody in. The catalogue also says how long the site keeps what it is given (`retention_years`, 20 when it says nothing, and at most): every night, what is older is destroyed ([ADR 27](docs/adr/0027-retention.md)), and so is what the site withdraws because no study needs it any more (`withdrawn`: the source, its tables, the decision and its day); `journalctl -u eds-blueprint-intake-retention` says how much.

A code of the warehouse means something once the site gives it a vocabulary ([ADR 25](docs/adr/0025-vocabulary.md)). The site downloads one from OHDSI's [Athena](https://athena.ohdsi.org), with at least CIM10, ICD10, CCAM, LOINC, ATC, UCUM and the standard vocabularies they map to, and names the archive in its inventory (`vocabulary_archive`). The codes no concept answers are listed every week on the warehouse's host, in `/var/lib/eds-blueprint-vocabulary/unmapped.csv` (at once with `systemctl start eds-blueprint-unmapped`): filled in, that list is the site's own map (`vocabulary_map`). Both are applied at the next deployment, whole or not at all.

A project works on a copy of what its committee allowed, in a workspace of its own ([ADR 38](docs/adr/0038-projects.md)). A site declares its projects in one file that its inventory names (`workspaces_projects`; the lab's [`projects.yaml`](deploy/inventories/lab/projects.yaml) is an example): the opinion and its reference, the last day, whether people are followed over time, whom and which days it is about, the tables, columns and codes it asks for, and its members. `eds projects FILE` checks it and prints it for the committee. Deploying again applies a change; what a date decides needs nobody. A project that ended, or that the file no longer names, has no workspace a minute later. `journalctl -u eds-blueprint-projects -u eds-blueprint-projects-copy` says what was opened, copied and closed. Copies are made every night from one o'clock, UTC (`workspaces_copied_again_at`): after the night's destructions.

A source that stopped sending a table for three months leaves a gap no row shows. Every Monday the warehouse's host writes how complete what each source deposited is, in `/var/lib/eds-blueprint-completeness` (at once with `systemctl start eds-blueprint-completeness`): for each type of stay and each table, the share of the stays that have a row, since when it is at its usual level, and the months it falls below half of it. `completeness.md` is the report, `completeness.csv` the numbers of each month; neither holds a row, nor a number below eleven.

On the first of every month (or every Monday, `traces_review_every: week`), the trace collector writes the report of the traces it received the month before: a program selects repeated failures, access outside the site's working hours (`traces_review_working_hours`), unusual volumes, gaps in the collection, and what administrators did; a holder of the `trace-reviewer` profile reads each report and signs it ([ADR 19](docs/adr/0019-trace-review.md)). Reports are kept, and purged, like the traces they quote. The report of other days, at the end of a project's entitlement for instance, is asked for on demand; every report the collector keeps is handed over to `review_handover_dir`:

```bash
cd deploy && uv run ansible-playbook --inventory inventories/<site> review.yml \
  -e review_handover_dir=<folder> -e review_first=YYYY-MM-DD -e review_last=YYYY-MM-DD
```

## Depositing data

What a hospital's systems may send is written in one place, the data dictionary: tables of patients, stays, diagnoses, acts, laboratory results, measurements and drugs, in codes, dates and numbers, with no field for free text, documents, genetic results or locations ([ADR 20](docs/adr/0020-deposit-format.md)). Whoever writes an extraction can start from a made-up deposit, then check their own; the report says what to correct, by table, field and line, and never quotes a value:

```bash
uv run eds intake dictionary                              # every field, how it is written, what will reach the warehouse of it
uv run eds intake example --out build/example             # a made-up deposit, and the catalogue that declares its source
uv run eds intake check build/example/<deposit> --sources build/example/sources.yaml
```

A site declares its sources in that catalogue: what each is, why the warehouse needs it, whose numbers its patients and stays bear (`numbering`), the tables it sends. Two sources that name the same numbering speak of the same patient by the same number, and share their pseudonym ([ADR 21](docs/adr/0021-pseudonyms.md)). A deposit replaces what its source had said of the patients it names, and of them alone: a first history of several million patients is better given in several deposits, a million at most in each ([ADR 36](docs/adr/0036-omop-made-apart.md)). `eds intake sources` prints it for the steering committee, and `eds audit --sources` attaches it to the dossier.

## Proving a site

The deployment proofs under [`tests/deployment/`](tests/deployment/) do not only read a site: they act on it. They create made-up people in the establishment's directory and in the identity provider, and remove them; they close a trial account by typing wrong passwords; they probe ports and TLS suites on every host; they run commands as root on each host; they run one more backup of each host and plant an outdated trial repository on the site's storage for that backup to delete. Run them only on an installation you are responsible for, with the agreement of whoever owns the directory, and never against anyone else's systems.

```bash
uv run pytest tests/deployment --inventory deploy/inventories/<site> --root <the site's root certificate> \
  --evidence-out=build/evidence/site.json --evidence-target=site
uv run eds audit --evidence build/evidence/product.json --evidence build/evidence/site.json \
  --site <the site's declarations> --inventory deploy/inventories/<site> --out build/dossier
```

`--evidence-target` says what was observed: `site` for an installation of the hospital, `lab` for the container lab. `eds audit` refuses to read the lab's evidence with a site's evidence or with a site's declarations.

## The `eds` command

```bash
uv run eds registry check    # validate the registry and the tests it names
uv run eds registry stats    # points by type, by what is delivered, by phase and by proof
uv run eds gate --evidence build/evidence/product.json
uv run eds audit --evidence build/evidence/product.json --out build/dossier
uv run eds audit --evidence … --inventory deploy/inventories/lab --out build/dossier   # with the site's flow matrix and rulesets attached
uv run eds intake check DEPOSIT --sources FILE   # would this deposit be accepted, and if not, why
uv run eds projects FILE                         # the projects a site declares, for its committee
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

| Phase | Content                                                                           | Status |
| ----- | --------------------------------------------------------------------------------- | ------ |
| 0     | Framing: the complete registry, architecture decisions                            | Delivered |
| 1     | Base: hardening, network, PKI, secrets, identity, bastion, logs, backups          | In progress |
| 2     | Warehouse: OMOP CDM 5.4, nominative zone, pseudonymisation, intake, retention      | In progress |
| 3     | Workspaces: one sealed space per project, minimised extraction, activity tracing  | In progress |
| 4     | Export airlock: automatic checks on what leaves, human validation, quarantine     | In progress |
| 5     | Portal: project requests, committee opinions, entitlements, transparency, rights  | Planned |
| 6     | Documentary kit: templates for the documents the hospital must produce            | Planned |
| 7     | Pilot in a hospital, external penetration test                                    | Planned |

Phase 1 so far: network filtering, the internal authority, the secrets store, traces, identity with the establishment's directory, administrators' access through the bastion, and backups. Still to come in phase 1: operating-system hardening, volume encryption and system audit, which need a real virtual machine to prove, and sign-in through the provider for the services of the later phases.

Phase 2 so far: the deposit format, its data dictionary, the check of a deposit, its pseudonymisation, its loading into OMOP, the databases of the two zones on their servers, the service that takes a source's files through all of it, oppositions, retention, and the door where a restricted team looks identities up, answers people who exercise their rights and finds the people a study looks for.

Phase 3 so far: the projects a site declares, each with its workspace, its accounts, its nightly copy and its pseudonyms. Still to come in phase 3: the door its members come in by.

Out of scope for the first version: free text, imaging, genetics and geolocation.

## Licence

Licensed under the [MIT License](LICENSE). Copyright (c) 2026 Issa Sanogo. One file, the definition of the OMOP tables, is adapted from OHDSI's and stays under the [Apache License 2.0](LICENSES/Apache-2.0.txt) ([what the repository quotes](OPEN_SOURCE_POLICY.md#what-the-repository-quotes)).

## Contributing and security

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Report a vulnerability as described in [`SECURITY.md`](SECURITY.md), never in a public issue.
