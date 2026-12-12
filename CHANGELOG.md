# Changelog

## Unreleased

- **Warehouse** ([ADR 22](docs/adr/0022-warehouse.md); points 5.1, 5.2.1.1, 5.2.1.2, 5.2.2, 5.8, 6.2, 8.3.2, SEC-PSE-1.1 to 1.4, SEC-PSE-2 to 4, SEC-LOG-5, SEC-LOG-6.1 and SEC-LOG-6.2, each in part). The tables of OMOP CDM 5.4, where every field that could name someone is held empty by the database, and the loading of a pseudonymised deposit into them. What was deposited is kept beside, and OMOP is worked out from it again whenever the site renews its vocabulary. The product brings no vocabulary. Nothing installs the warehouse on a site yet.
- **Pseudonymisation** ([ADR 21](docs/adr/0021-pseudonyms.md); points 5.5, SEC-PSE-1.1 to 1.3, SEC-PSE-2, SEC-PSE-3 and SEC-LOG-4, each in part). An accepted deposit is parted in two: identities and the hospital's numbers go to a table of correspondence, sealed with keys its database never receives; what is left bears pseudonyms drawn at random. An identity is looked up only for a purpose the référentiel gives, which the database writes down. Nothing installs that table on a site yet. **A catalogue of sources now names each source's `numbering`**: whose numbers its patients and stays bear.
- **Deposit format** ([ADR 20](docs/adr/0020-deposit-format.md); points 5.1, 5.2.1.2, 5.2.2, 7.1, 8.3.2, SEC-PSE-4, SEC-LOG-6.1 and SEC-LOG-6.2, each in part). A closed data dictionary, drawn from the common core of French hospital warehouses as two guides of Assistance publique – Hôpitaux de Paris publish it, says what a source may deposit. `eds intake` prints it, checks a site's catalogue of sources, checks a deposit without quoting it, and writes made-up deposits. The dossier attaches the dictionary, and the catalogue with `eds audit --sources`.
- **Review of the traces** ([ADR 19](docs/adr/0019-trace-review.md), SEC-JOU-3). The trace collector writes, every month or every week, the report of the traces it received: repeated failures, accounts the identity provider closed, access outside working hours, unusual volumes, gaps in the collection, and what administrators did. `review.yml` writes the report of any days asked for and hands the reports over. An inventory needs nothing new; `traces_review_*` in the role's defaults says what a site may set.

What the repository says is brought in line with what it does and proves.

- **Registry.** Each point carries a `state` (`delivered`, `partial`, `planned`, `site`) that the loader checks against its proofs. Its text is split by what it can claim: `response` holds only what the platform does today and a test proves, `planned` holds what is not built yet, in the future tense, and `establishment` holds what only the establishment can establish. A planned or partly delivered point is never answered "Vrai".
- **Not applicable by design.** Such a point must name a proof of the exclusion, and is "N/A" only while every one of its proofs is green; until then it is "À établir".
- **Evidence.** A run says what it observed: `--evidence-target` takes `code`, `lab` or `site`, and `--evidence-scope` is gone. Evidence files are of schema 2; a file of schema 1 is refused, and the proofs are run again.
- **Demonstration dossier.** A dossier built with the lab's evidence is titled « Dossier de démonstration », says in every file that it describes the lab and no establishment, and writes an answer that rests on a proof run on the lab as "Vrai (lab)". `eds audit` and `eds gate` refuse the lab's evidence together with a site's; `eds audit` refuses it together with a site's declarations.
- **Dossier.** Every generated file carries the reserve and the statement of independence. The dossier reports what the proofs and the declarations establish, and no longer speaks of a conforming warehouse. `dossier.json` is of schema 2; `matrice.csv` gains the columns `livraison` and `reserve`. `MANIFEST.sha256` is described as what it is: a way to notice an accidental alteration, unsigned.
- **Figures.** `eds registry stats` counts the points by state, and `--markdown` prints the table the README publishes; a test fails when the two differ.
- **References.** The registry names the CNIL's deliberation and check-list with their dates and addresses, and says that the official wording prevails. Statements about the RGS, ANSSI's guides and the CNIL's recommendation on passwords are given as the project's reading. SEC-AUT-1.2 says what its proof shows: a short list of common passwords written for the project.
- **Documentation.** The README, the decision records, `SECURITY.md`, `CONTRIBUTING.md` and the licence policy use the present tense only for what the tree holds. One code of conduct, at the root. Vulnerabilities are reported through GitHub's private form only.

## 0.1.0 (2026-12-11)

First development snapshot, published under the MIT License. It is not a release that passed `eds gate --release`, and it is not meant for production.

- The registry of the 116 points of the CNIL's check-list, with `eds registry`, `eds gate` and `eds audit`.
- Eight Ansible roles for the base of the platform (`filtering`, `software`, `pki`, `secrets`, `traces`, `identity`, `backup`, `administration`), and the deployment proofs of what they install.
- The container lab the roles are deployed on and proven against.
- No warehouse, no pseudonymisation, no workspace, no export airlock and no portal yet.
