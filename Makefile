.DEFAULT_GOAL := help
.PHONY: help check format lint types test test-hosts scale registry gate secrets audit clean \
	lab lab-up lab-bootstrap lab-sign-in lab-deploy lab-prove lab-soak lab-renew lab-emergency lab-status lab-down

EVIDENCE := build/evidence
PATIENTS := 50000
DOSSIER := build/dossier
LAB := docker compose --file lab/compose.yaml
LAB_INVENTORY := inventories/lab
# The lab's administrator, and the account its hosts were installed with, which deploys first.
LAB_ADMINISTRATOR := lab-admin
LAB_BOOTSTRAP := --extra-vars ansible_user=labadmin --extra-vars ansible_ssh_private_key_file=../.lab/id_ed25519
# The lab's offline root, which also signs emergency certificates.
LAB_ROOT := --dir .lab/pki --passphrase-file .lab/pki-passphrase
LAB_KEY := .lab/people/$(LAB_ADMINISTRATOR)

help: ## List the targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-12s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

check: lint types test test-hosts registry gate ## Everything that needs no lab: lint, types, tests, registry, gate

format: ## Rewrite the code in the project's style
	uv run ruff format .
	uv run ruff check --fix .

lint: ## Style, static analysis, workflow, shell and deployment checks
	uv run ruff format --check .
	uv run ruff check .
	actionlint
	zizmor --quiet .github/workflows
	shellcheck lab/image/*.sh scripts/*.sh
	python3 scripts/check-conflict-markers.py
	python3 scripts/check-forbidden-paths.py
	cd deploy && uv run ansible-lint . ../tests/deployment/observe.yml ../tests/deployment/directory.yml ../tests/deployment/deposit.yml ../tests/deployment/reidentify.yml

types: ## Static typing
	uv run mypy

# Under a project name of its own, so that two runs at once do not meet.
test-hosts: ## Tests of what the hosts run, with Debian's own Python and libraries
	project="eds-blueprint-tests-$$$$"; \
	EDS_TEST_PASSWORD="$$(uv run python -c 'import secrets; print(secrets.token_urlsafe(24))')"; \
	export EDS_TEST_PASSWORD; \
	docker compose --project-name "$$project" --file tests/compose.yaml run --rm --build debian \
		&& docker compose --project-name "$$project" --file tests/compose.yaml run --rm --no-deps \
			--user root --cap-add CHOWN --cap-add DAC_OVERRIDE debian \
			python3 -m pytest -q -p no:cacheprovider tests/intake/test_rights.py; \
	outcome=$$?; \
	docker compose --project-name "$$project" --file tests/compose.yaml down --volumes --timeout 0; \
	exit $$outcome

test: ## Tests with coverage; records the product proofs
	uv run coverage erase
	uv run coverage run -m pytest --ignore=tests/deployment --evidence-out=$(EVIDENCE)/product.json
	uv run coverage combine --quiet
	uv run coverage report

scale: ## Time the warehouse on made-up patients, a gigabyte of memory for 50,000 (PATIENTS=50000)
	uv run python -m tests.scale --patients $(PATIENTS)

registry: ## Validate the compliance registry and the tests it names
	uv run eds registry check

gate: ## Refuse a change whose proofs are not green (run `make test` first)
	uv run eds gate --evidence $(EVIDENCE)/product.json

secrets: ## Look for secrets in the history
	gitleaks git --no-banner --redact .

audit: ## Write the dossier from every evidence run in build/evidence; with the lab's, a demonstration
	rm -rf $(DOSSIER)
	uv run eds audit $(addprefix --evidence ,$(sort $(wildcard $(EVIDENCE)/*.json))) \
		$(if $(wildcard $(EVIDENCE)/lab.json),--inventory deploy/$(LAB_INVENTORY)) --out $(DOSSIER)

lab: lab-up lab-bootstrap lab-deploy lab-prove ## Start the lab, install the platform, deploy it as its administrator, prove it

lab-up: ## Start the lab: five Debian 13 hosts and the hospital's side, its directory included
	mkdir -p .lab
	test -f .lab/id_ed25519 || ssh-keygen -q -t ed25519 -N '' -C eds-blueprint-lab -f .lab/id_ed25519
	rm -f .lab/known_hosts
	test -f .lab/pki-passphrase || uv run python -c "import secrets; print(secrets.token_urlsafe(32))" > .lab/pki-passphrase
	mkdir -p -m 0700 .lab/people
	test -f .lab/people/$(LAB_ADMINISTRATOR) || ssh-keygen -q -t ed25519 -N '' -C $(LAB_ADMINISTRATOR) -f .lab/people/$(LAB_ADMINISTRATOR)
	mkdir -p -m 0755 .lab/backup-storage
	mkdir -p -m 0700 .lab/sources/keys
	test -f .lab/sources/dossier-patient || ssh-keygen -q -t ed25519 -N '' -C dossier-patient -f .lab/sources/dossier-patient
	cp .lab/sources/dossier-patient.pub .lab/sources/keys/
	test -f .lab/sources/sources.yaml || (uv run eds intake example --patients 1 --out .lab/sources/example >/dev/null \
		&& mv .lab/sources/example/sources.yaml .lab/sources/sources.yaml && rm -r .lab/sources/example)
	mkdir -p -m 0700 .lab/vocabulary
	test -f .lab/vocabulary/athena.zip || uv run python -m tests.warehouse.vocabulary .lab/vocabulary
	$(LAB) up --detach --build --wait
	$(LAB) exec site cut -d ' ' -f 1,2 /etc/ssh/ssh_host_ed25519_key.pub > .lab/backup-storage-host-key
	mkdir -p -m 0700 .lab/directory
	$(LAB) exec site cat /etc/lab/directory/root.crt > .lab/directory/root.crt
	(umask 077 && $(LAB) exec site cat /etc/lab/directory/reader-password > .lab/directory/reader-password)

lab-bootstrap: ## Deploy the lab the first time, as the account its hosts were installed with
	cd deploy && uv run ansible-playbook --inventory $(LAB_INVENTORY) $(LAB_BOOTSTRAP) site.yml

lab-sign-in: ## Sign in as the lab's administrator and get their SSH certificate
	uv run python -m tests.deployment.administrator --name $(LAB_ADMINISTRATOR) --people .lab/people \
		--root .lab/pki/root_ca.crt --via svc:443=127.0.0.1:2443 --via svc:8443=127.0.0.1:2843

lab-deploy: lab-sign-in ## Deploy the platform on the lab, as its administrator
	cd deploy && uv run ansible-playbook --inventory $(LAB_INVENTORY) site.yml

lab-prove: lab-sign-in ## Run the deployment proofs against the lab; records them
	uv run eds pki emergency $(LAB_ROOT) --inventory deploy/$(LAB_INVENTORY) \
		--name $(LAB_ADMINISTRATOR) --public-key $(LAB_KEY).pub --minutes 15 \
		--out $(LAB_KEY)-emergency-cert.pub
	uv run pytest tests/deployment --inventory deploy/$(LAB_INVENTORY) \
		--root .lab/pki/root_ca.crt --via svc:443=127.0.0.1:2443 --via svc:8443=127.0.0.1:2843 \
		--via nom:443=127.0.0.1:2444 --internet-target deb.debian.org:80 \
		--emergency-certificate $(LAB_KEY)-emergency-cert.pub \
		--evidence-out=$(EVIDENCE)/lab.json --evidence-target=lab
	uv run eds gate --evidence $(EVIDENCE)/lab.json

lab-soak: ## Outlast a lab certificate's life, renew the correspondence's keys, then prove again
	sleep 420
	$(MAKE) lab-renew
	$(MAKE) lab-prove

lab-renew: lab-sign-in ## Put the lab's table of correspondence under new keys
	cd deploy && uv run ansible-playbook --inventory $(LAB_INVENTORY) renew.yml

lab-emergency: ## Sign the lab's administrator an emergency certificate, offline, for an hour
	uv run eds pki emergency $(LAB_ROOT) --inventory deploy/$(LAB_INVENTORY) \
		--name $(LAB_ADMINISTRATOR) --public-key $(LAB_KEY).pub

# The platform's services as systemd sees them: what failed, what restarted.
# Never a journal's content, which a public log would show.
LAB_SERVICES := 'eds-blueprint-*' keycloak.service openbao.service step-ca.service 'postgresql@*' rsyslog.service ssh.service
LAB_STATUS := for unit in $$(systemctl list-units --all --plain --no-legend $(LAB_SERVICES) | cut -d " " -f 1); \
	do systemctl show "$$unit" --property Id,ActiveState,Result,NRestarts | paste -sd " " -; done

lab-status: ## Say how each lab host's services stand: failed units, results, restarts
	for host in adm svc nom eds esp; do \
		echo "== $$host"; \
		$(LAB) exec -T $$host systemctl --failed --no-legend --plain || true; \
		$(LAB) exec -T $$host sh -c '$(LAB_STATUS)' || true; \
	done

lab-down: ## Destroy the lab and its keys
	$(LAB) down --volumes --remove-orphans
	rm -rf .lab

clean: ## Remove what the targets generate
	rm -rf build .coverage .coverage.* .mypy_cache .pytest_cache .ruff_cache
