from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from eds import __version__
from eds.cli import CANNOT_RUN, FOUND_PROBLEMS, OK, main
from eds.compliance.evidence import Outcome, Target, write_run
from eds.entitlements.profiles import platform_profiles, render_profiles
from eds.intake.dictionary import platform_dictionary, render_dictionary
from eds.intake.example import example_catalogue
from tests.support import (
    SMALL_FORMAT,
    RegistryWriter,
    evidence_run,
    inventory_file,
    mixed,
    organisational,
    partial,
    planned,
    technical,
)

TEST = "tests/test_network.py::test_undeclared_flow_is_dropped"


@pytest.fixture
def project(write_registry: RegistryWriter, tmp_path: Path) -> Path:
    """A project root with a valid registry and the test it names."""
    write_registry()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_network.py").write_text(
        "def test_undeclared_flow_is_dropped(): ...\n", encoding="utf-8"
    )
    return tmp_path


def registry_options(project: Path) -> list[str]:
    return ["--registry", str(project / "compliance"), "--framework", "demo"]


def evidence_file(project: Path, outcome: Outcome, target: Target = Target.CODE) -> str:
    path = project / f"{target.value}.json"
    write_run(evidence_run({TEST: outcome}, target=target), path)
    return str(path)


def test_registry_check_accepts_a_valid_registry(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = [*registry_options(project), "--project-root", str(project)]
    assert main(["registry", "check", *options]) == OK
    assert capsys.readouterr().out == "demo: 3 points, registry is valid\n"


def test_registry_check_reports_an_invalid_registry(
    write_registry: RegistryWriter, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_registry([organisational(), technical(component="nope")])
    code = main(["registry", "check", "--registry", str(root), "--framework", "demo"])
    assert code == FOUND_PROBLEMS
    assert "SEC-1: unknown component `nope`" in capsys.readouterr().err


def test_registry_check_reports_a_test_that_does_not_exist(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "tests" / "test_network.py").write_text("", encoding="utf-8")
    options = [*registry_options(project), "--project-root", str(project)]
    assert main(["registry", "check", *options]) == FOUND_PROBLEMS
    assert "is not defined" in capsys.readouterr().err


def test_registry_stats_counts_points_and_proofs(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["registry", "stats", *registry_options(project)]) == OK
    out = capsys.readouterr().out
    assert out.startswith("Référentiel de démonstration: 3 points\n")
    assert "technical          1" in out
    assert "By state (what the proofs show is delivered today)" in out
    assert "delivered          2" in out
    assert "site               1" in out
    assert "phase 1         2     2 /   2" in out
    assert "product            2 /   2" in out


def test_registry_stats_prints_the_table_the_readme_publishes(
    write_registry: RegistryWriter, capsys: pytest.CaptureFixture[str]
) -> None:
    points = [
        organisational(),
        technical(),
        partial(technical("SEC-2", row=3)),
        planned(technical("SEC-3", row=4)),
        planned(mixed("SEC-4", row=5)),
    ]
    options = ["--registry", str(write_registry(points)), "--framework", "demo"]
    assert main(["registry", "stats", "--markdown", *options]) == OK
    assert capsys.readouterr().out == (
        "| Type of point | Points | Delivered | Partly delivered | Planned | Site alone |\n"
        "| --- | ---: | ---: | ---: | ---: | ---: |\n"
        "| Technical | 3 | 1 | 1 | 1 | 0 |\n"
        "| Mixed | 1 | 0 | 0 | 1 | 0 |\n"
        "| Organisational | 1 | 0 | 0 | 0 | 1 |\n"
        "| **Total** | **5** | **1** | **1** | **2** | **1** |\n"
        "\n"
        "The registry names 5 proofs: 2 name a test, 3 wait for theirs.\n"
    )


def test_gate_passes_on_green_proofs(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    options = [*registry_options(project), "--evidence", evidence_file(project, Outcome.PASSED)]
    assert main(["gate", *options]) == OK
    assert capsys.readouterr().out == "gate passed for the change\n"


def test_gate_refuses_a_failed_proof(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    options = [*registry_options(project), "--evidence", evidence_file(project, Outcome.FAILED)]
    assert main(["gate", *options]) == FOUND_PROBLEMS
    err = capsys.readouterr().err
    assert "SEC-1/undeclared-flow-dropped" in err
    assert "gate refused the change: 2 violation(s)" in err


def test_release_gate_wants_every_scope_proven(
    write_registry: RegistryWriter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proof = technical()["proofs"][0] | {"scope": "deployment"}
    root = write_registry([organisational(), technical(proofs=[proof])])
    options = ["--registry", str(root), "--framework", "demo"]
    assert main(["gate", *options]) == OK
    assert main(["gate", *options, "--release"]) == FOUND_PROBLEMS
    assert "gate refused the release" in capsys.readouterr().err


def test_audit_writes_the_dossier(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    site = project / "site.yaml"
    site.write_text("name: Centre hospitalier d'exemple\n", encoding="utf-8")
    out = project / "dossier"
    options = [
        *registry_options(project),
        "--evidence",
        evidence_file(project, Outcome.PASSED),
        "--site",
        str(site),
        "--out",
        str(out),
    ]
    assert main(["audit", *options]) == OK
    assert (out / "matrice.md").is_file()
    assert "Centre hospitalier d'exemple" in (out / "index.md").read_text(encoding="utf-8")
    said = capsys.readouterr().out
    assert "11 files written" in said
    assert "demonstration" not in said
    # What the release itself says is attached whatever the site gave.
    profiles = out / "pieces" / "profils-d-habilitation" / "profils-d-habilitation.md"
    assert profiles.read_text(encoding="utf-8") == render_profiles(platform_profiles())

    # A dossier is a dated record: it is never written over.
    assert main(["audit", *options]) == CANNOT_RUN
    assert "already exists" in capsys.readouterr().err


def deployed(write_registry: RegistryWriter) -> list[str]:
    """A registry whose technical point is proven on an installation."""
    proof = technical()["proofs"][0] | {"scope": "deployment"}
    root = write_registry([organisational(), technical(proofs=[proof])])
    return ["--registry", str(root), "--framework", "demo"]


def test_audit_on_the_lab_writes_a_demonstration(
    write_registry: RegistryWriter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "dossier"
    lab = evidence_file(tmp_path, Outcome.PASSED, Target.LAB)
    options = [*deployed(write_registry), "--evidence", lab, "--out", str(out)]
    assert main(["audit", *options]) == OK
    said = capsys.readouterr().out
    assert "(À établir: 1, Vrai (lab): 1)" in said
    assert "a demonstration: its deployment proofs ran on the lab" in said
    assert (out / "index.md").read_text(encoding="utf-8").startswith("# Dossier de démonstration")
    assert (out / "preuves" / "01-lab.json").is_file()


def test_audit_refuses_to_let_the_lab_answer_for_a_site(
    write_registry: RegistryWriter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "dossier"
    registry = deployed(write_registry)
    lab = evidence_file(tmp_path, Outcome.PASSED, Target.LAB)
    on_site = evidence_file(tmp_path, Outcome.PASSED, Target.SITE)
    site = tmp_path / "site.yaml"
    site.write_text("name: Centre hospitalier d'exemple\n", encoding="utf-8")

    with_declarations = ["--evidence", lab, "--site", str(site), "--out", str(out)]
    assert main(["audit", *registry, *with_declarations]) == CANNOT_RUN
    assert "cannot be read with a site's declarations" in capsys.readouterr().err

    both = ["--evidence", lab, "--evidence", on_site]
    assert main(["audit", *registry, *both, "--out", str(out)]) == CANNOT_RUN
    assert "the lab's results never stand in for a site's" in capsys.readouterr().err
    assert main(["gate", *registry, *both]) == CANNOT_RUN
    assert "the lab's results never stand in for a site's" in capsys.readouterr().err
    assert not out.exists()

    # The site's own evidence, with its declarations, is what a dossier of the site is made of.
    assert (
        main(["audit", *registry, "--evidence", on_site, "--site", str(site), "--out", str(out)])
        == OK
    )
    assert "Vrai (lab)" not in capsys.readouterr().out


def test_an_evidence_run_of_the_older_schema_is_refused(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = project / "old.json"
    old.write_text('{"schema_version": 1, "scope": "deployment", "target": "lab"}', "utf-8")
    assert main(["gate", *registry_options(project), "--evidence", str(old)]) == CANNOT_RUN
    assert "run the proofs again" in capsys.readouterr().err


def test_unusable_inputs_stop_the_command(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = ["--out", str(project / "dossier")]
    missing_registry = ["--registry", str(project / "absent"), "--framework", "demo"]
    assert main(["audit", *missing_registry, *out]) == CANNOT_RUN
    assert "no such framework directory" in capsys.readouterr().err

    missing_evidence = ["--evidence", str(project / "absent.json")]
    assert main(["gate", *registry_options(project), *missing_evidence]) == CANNOT_RUN
    assert "absent.json" in capsys.readouterr().err

    bad_site = project / "site.yaml"
    bad_site.write_text("declarations: {}\n", encoding="utf-8")
    options = [*registry_options(project), "--site", str(bad_site), *out]
    assert main(["audit", *options]) == CANNOT_RUN
    assert "name" in capsys.readouterr().err
    assert not (project / "dossier").exists()


def test_the_module_runs_as_a_command() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "eds", "--version"], capture_output=True, text=True, check=True
    )
    assert done.stdout == f"eds {__version__}\n"


def test_network_rules_prints_a_hosts_ruleset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = str(inventory_file(tmp_path))
    assert main(["network", "rules", "--inventory", site, "--host", "eds"]) == OK
    ruleset = capsys.readouterr().out
    assert ruleset.startswith("#!/usr/sbin/nft -f\n")
    assert 'ip saddr 192.0.2.10 tcp dport 22 accept comment "administration"' in ruleset
    assert ruleset.endswith("}\n")


def test_network_rules_refuses_a_host_outside_the_platform(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = str(inventory_file(tmp_path))
    assert main(["network", "rules", "--inventory", site, "--host", "sih"]) == CANNOT_RUN
    assert capsys.readouterr().err == "`sih` is not a host of the platform\n"


def test_network_flows_prints_the_deployed_matrix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["network", "flows", "--inventory", str(inventory_file(tmp_path))]) == OK
    table = capsys.readouterr().out
    assert table.startswith("# Matrice de flux déployée\n")
    assert "| `administration` | admin (adm 192.0.2.10) |" in table


def test_network_commands_refuse_a_topology_that_breaks_the_zones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mixed_up = SMALL_FORMAT | {"eds": ("192.0.2.13", ["warehouse", "nominative"])}
    site = str(inventory_file(tmp_path, mixed_up))
    assert main(["network", "flows", "--inventory", site]) == FOUND_PROBLEMS
    assert capsys.readouterr().err == (
        "`eds` carries `nominative` and `warehouse`, which never share a host\n"
    )


def test_network_commands_need_a_readable_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    absent = str(tmp_path / "absent")
    assert main(["network", "flows", "--inventory", absent]) == CANNOT_RUN
    assert "no inventory at" in capsys.readouterr().err


def test_entitlements_profiles_prints_the_closed_list(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["entitlements", "profiles"]) == OK
    table = capsys.readouterr().out
    assert table.startswith("# Profils d'habilitation\n")
    assert table == render_profiles(platform_profiles())


def test_audit_attaches_the_sites_network_exports(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = project / "dossier"
    site = str(inventory_file(tmp_path))
    assert main(["audit", *registry_options(project), "--inventory", site, "--out", str(out)]) == OK
    flows = (out / "pieces" / "matrice-de-flux" / "matrice-de-flux.md").read_text(encoding="utf-8")
    assert flows.startswith("# Matrice de flux déployée\n")
    rules = sorted(path.name for path in (out / "pieces" / "regles-de-filtrage").iterdir())
    assert rules == ["adm.nft", "eds.nft", "esp.nft", "nom.nft", "svc.nft"]
    assert "16 files written" in capsys.readouterr().out


def test_audit_refuses_an_inventory_it_cannot_read(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = [*registry_options(project), "--inventory", str(project / "absent")]
    assert main(["audit", *options, "--out", str(project / "dossier")]) == CANNOT_RUN
    assert "no inventory at" in capsys.readouterr().err
    assert not (project / "dossier").exists()


def test_pki_creates_a_root_and_signs_the_issuer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    passphrase = tmp_path / "passphrase"
    passphrase.write_text("a made-up passphrase for tests\n", encoding="utf-8")
    root = ["--dir", str(tmp_path / "pki"), "--passphrase-file", str(passphrase)]
    assert main(["pki", "root", *root, "--site", "lab"]) == OK
    output = capsys.readouterr().out
    assert "root authority created" in output
    assert "offline once the site is deployed" in output

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EDS Blueprint Issuing CA (lab)")])
    csr = x509.CertificateSigningRequestBuilder().subject_name(name).sign(key, hashes.SHA256())
    request = tmp_path / "issuer.csr"
    request.write_bytes(csr.public_bytes(serialization.Encoding.PEM))
    assert main(["pki", "issuer", *root, "--request", str(request)]) == OK
    issued = x509.load_pem_x509_certificate(capsys.readouterr().out.encode("ascii"))
    assert issued.subject == name

    assert main(["pki", "root", *root, "--site", "lab"]) == CANNOT_RUN
    assert "never replaced in place" in capsys.readouterr().err
    assert main(["pki", "issuer", *root, "--request", str(tmp_path / "absent")]) == CANNOT_RUN
    assert "cannot read the request" in capsys.readouterr().err


def test_intake_prints_the_dictionary(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["intake", "dictionary"]) == OK
    assert capsys.readouterr().out == render_dictionary(platform_dictionary())


def test_a_made_up_deposit_is_written_then_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "example"
    assert main(["intake", "example", "--out", str(out), "--patients", "3"]) == OK
    [deposit] = [path for path in out.iterdir() if path.is_dir()]
    sources = ["--sources", str(out / "sources.yaml")]
    assert f"eds intake check {deposit} --sources {sources[1]}" in capsys.readouterr().out
    assert main(["intake", "check", str(deposit), *sources]) == OK
    assert capsys.readouterr().out.startswith("# Dépôt accepté\n")

    (deposit / "acte.csv").write_text("", encoding="utf-8")
    assert main(["intake", "check", str(deposit), *sources]) == FOUND_PROBLEMS
    assert "# Dépôt refusé" in capsys.readouterr().out
    assert main(["intake", "check", str(deposit), *sources, "--json"]) == FOUND_PROBLEMS
    [refusal] = json.loads(capsys.readouterr().out)["refusals"]
    assert refusal == {"rule": "altered-file", "table": "acte", "about": None}

    # What is there is never written over, a site's own catalogue least of all.
    site = tmp_path / "site"
    site.mkdir()
    (site / "sources.yaml").write_text("sources: the site's own", encoding="utf-8")
    assert main(["intake", "example", "--out", str(site)]) == CANNOT_RUN
    assert "cannot write to" in capsys.readouterr().err
    assert [path.name for path in site.iterdir()] == ["sources.yaml"]
    assert (site / "sources.yaml").read_text(encoding="utf-8") == "sources: the site's own"
    assert main(["intake", "example", "--out", str(tmp_path), "--patients", "0"]) == CANNOT_RUN


def test_the_catalogue_of_sources_is_printed_and_attached(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sources = project / "sources.yaml"
    sources.write_text(yaml.safe_dump(example_catalogue(platform_dictionary())), encoding="utf-8")
    assert main(["intake", "sources", "--sources", str(sources)]) == OK
    shown = capsys.readouterr().out
    assert "`dossier-patient`" in shown
    options = [*registry_options(project), "--evidence", evidence_file(project, Outcome.PASSED)]
    out = project / "dossier"
    assert main(["audit", *options, "--sources", str(sources), "--out", str(out)]) == OK
    pieces = out / "pieces"
    attached = pieces / "catalogue-des-sources" / "catalogue-des-sources.md"
    assert attached.read_text(encoding="utf-8") == shown
    assert (pieces / "dictionnaire-des-donnees" / "dictionnaire-des-donnees.md").is_file()

    sources.write_text("sources: []", encoding="utf-8")
    assert main(["intake", "sources", "--sources", str(sources)]) == CANNOT_RUN
    assert "sources" in capsys.readouterr().err
