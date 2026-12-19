"""The `eds` command.

Exit status: 0 when the command succeeded, 1 when it ran and found a problem
(an invalid registry, a refused gate), 2 when it could not run (bad usage, an
unreadable input).
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from eds import __version__
from eds.administration.administrators import (
    AdministrationError,
    administration,
    render_administration,
    sources,
)
from eds.compliance.assessment import gate
from eds.compliance.dossier import DossierError, build_dossier, write_dossier
from eds.compliance.evidence import EvidenceError, EvidenceRun, now, read_run
from eds.compliance.model import Export, ProofScope
from eds.compliance.registry import (
    DEFAULT_FRAMEWORK,
    Registry,
    RegistryError,
    check_test_references,
    load_registry,
)
from eds.compliance.site import SiteError, load_site
from eds.compliance.stats import count, render_markdown, render_text
from eds.entitlements.profiles import platform_profiles, render_profiles
from eds.host import bundle
from eds.identity.accounts import hand_over, temporary_password
from eds.identity.directory import DirectoryError, drift, render_directory
from eds.identity.realm import REALM, client_drift, render_realm
from eds.intake.deposit import check_deposit, render_report
from eds.intake.dictionary import platform_dictionary, render_dictionary
from eds.intake.doors import DoorsError, render_doors
from eds.intake.example import SOURCES, write_example
from eds.intake.sources import Catalogue, CatalogueError, load_catalogue, render_catalogue
from eds.network.filtering import render_flow_table, render_nftables
from eds.network.inventory import InventoryError, read_inventory, read_topology
from eds.network.matrix import platform_matrix
from eds.network.topology import Topology, TopologyError, from_inventory
from eds.pki.authority import ROOT_KEY, PkiError, create_root, read_passphrase, sign_issuer
from eds.pki.emergency import (
    EMERGENCY_LIFETIME,
    LONGEST_EMERGENCY,
    create_emergency_key,
    emergency_certificate,
)
from eds.projects.declared import ProjectsError, load_projects, render_projects
from eds.reidentification.address import URL
from eds.reidentification.officer import Mail

OK, FOUND_PROBLEMS, CANNOT_RUN = 0, 1, 2


class _CannotRunError(Exception):
    pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eds",
        description="EDS Blueprint: building blocks for a health-data warehouse platform, "
        "with the regulator's check-list kept as code.",
    )
    parser.add_argument("--version", action="version", version=f"eds {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def with_registry(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--registry",
            type=Path,
            default=Path("compliance"),
            help="registry root (default: ./compliance)",
        )
        command.add_argument(
            "--framework",
            default=DEFAULT_FRAMEWORK,
            help=f"check-list to use (default: {DEFAULT_FRAMEWORK})",
        )

    registry = commands.add_parser("registry", help="inspect the compliance registry")
    registry_commands = registry.add_subparsers(dest="action", required=True, metavar="ACTION")
    check = registry_commands.add_parser(
        "check", help="validate the registry and the tests it names"
    )
    with_registry(check)
    check.add_argument(
        "--project-root",
        type=Path,
        default=Path(),
        help="directory the test paths are relative to (default: .)",
    )
    stats = registry_commands.add_parser(
        "stats", help="count points by type, by what is delivered, by phase and by proof"
    )
    with_registry(stats)
    stats.add_argument(
        "--markdown",
        action="store_true",
        help="print the coverage table the README publishes, and nothing else",
    )

    gate_command = commands.add_parser(
        "gate", help="refuse a change, or a release, whose proofs are not green"
    )
    with_registry(gate_command)
    gate_command.add_argument(
        "--evidence",
        type=Path,
        action="append",
        default=[],
        metavar="FILE",
        help="evidence run to take into account (repeatable)",
    )
    gate_command.add_argument(
        "--release",
        action="store_true",
        help="also refuse any technical or mixed point left without a test",
    )

    audit = commands.add_parser(
        "audit",
        help="write the dossier: what the proofs and a site's declarations establish, "
        "point by point",
    )
    with_registry(audit)
    audit.add_argument(
        "--evidence",
        type=Path,
        action="append",
        default=[],
        metavar="FILE",
        help="evidence run to take into account (repeatable)",
    )
    audit.add_argument(
        "--site",
        type=Path,
        help="the site's declarations file; refused with evidence from the lab",
    )
    audit.add_argument(
        "--inventory",
        type=Path,
        help="the site's Ansible inventory, to attach its flow matrix and filtering rules",
    )
    audit.add_argument("--sources", type=Path, help="the site's catalogue of sources, to attach it")
    audit.add_argument("--out", type=Path, required=True, help="directory to write the dossier to")

    bundle_command = commands.add_parser(
        "bundle", help="write the code the platform's hosts run, as one file for the deployment"
    )
    bundle_command.add_argument("--out", type=Path, required=True, help="the file to write")

    network = commands.add_parser("network", help="derive a site's filtering from the flow matrix")
    network_commands = network.add_subparsers(dest="action", required=True, metavar="ACTION")

    def with_inventory(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--inventory", type=Path, required=True, help="the site's Ansible inventory"
        )

    rules = network_commands.add_parser("rules", help="print a host's nftables configuration")
    with_inventory(rules)
    rules.add_argument("--host", required=True, help="inventory name of the host")
    flows = network_commands.add_parser(
        "flows", help="print the flow matrix as deployed on the site, for the dossier"
    )
    with_inventory(flows)

    entitlements = commands.add_parser("entitlements", help="see how people are let in")
    entitlements_commands = entitlements.add_subparsers(
        dest="action", required=True, metavar="ACTION"
    )
    entitlements_commands.add_parser(
        "profiles", help="print the entitlement profiles, as the dossier attaches them"
    )

    identity = commands.add_parser("identity", help="see how people sign in")
    identity_commands = identity.add_subparsers(dest="action", required=True, metavar="ACTION")
    realm = identity_commands.add_parser(
        "realm", help="print what deployment hands the identity provider, as JSON"
    )
    realm.add_argument(
        "--reidentification",
        required=True,
        metavar="URL",
        help="the address the restricted team looks identities up at: https://, then a name",
    )
    identity_commands.add_parser(
        "client-drift",
        help="read a client as it should be and as the provider holds it (`wanted` and `held`, "
        "JSON, standard input); print what differs",
    )
    directory = identity_commands.add_parser(
        "directory",
        help="print how the identity provider reads the site's directory, as JSON",
    )
    with_inventory(directory)
    directory_drift = identity_commands.add_parser(
        "directory-drift",
        help="read the directory's component as the provider holds it (JSON, standard input); "
        "print what differs from the site's declaration",
    )
    with_inventory(directory_drift)
    temporary = identity_commands.add_parser(
        "temporary-password",
        help="write a first password the provider accepts, to be changed, in a file only you read",
    )
    temporary.add_argument("--out", type=Path, required=True, help="the file to write it to")

    reidentification = commands.add_parser(
        "reidentification", help="check how the restricted team's door is set up"
    )
    officer = reidentification.add_subparsers(
        dest="action", required=True, metavar="ACTION"
    ).add_parser(
        "officer",
        help="check how the data-protection officer is written to (JSON, standard input)",
    )
    officer.add_argument(
        "--root", type=Path, help="the root that signed the relay's certificate, in PEM"
    )

    projects = commands.add_parser(
        "projects", help="check the projects the site declares, and print them for its committee"
    )
    projects.add_argument("file", type=Path, help="the site's file of projects")

    intake = commands.add_parser("intake", help="check what a source deposits for the warehouse")
    intake_commands = intake.add_subparsers(dest="action", required=True, metavar="ACTION")

    def with_sources(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--sources", type=Path, required=True, help="the site's catalogue of sources"
        )

    intake_commands.add_parser(
        "dictionary", help="print the data dictionary: every field a deposit may hold"
    )
    catalogue = intake_commands.add_parser(
        "sources", help="check the site's catalogue of sources, and print it for its committee"
    )
    with_sources(catalogue)
    deposit = intake_commands.add_parser(
        "check", help="check a deposit and report on it, without quoting any of its values"
    )
    deposit.add_argument("deposit", type=Path, help="the deposit's folder")
    with_sources(deposit)
    deposit.add_argument(
        "--json", action="store_true", help="print the report as JSON, for a program"
    )
    doors = intake_commands.add_parser(
        "doors", help="print which sources may deposit and how they are let in, as JSON"
    )
    doors.add_argument(
        "--sources", type=Path, help="the site's catalogue of sources, if it has one"
    )
    doors.add_argument(
        "--keys", type=Path, help="directory of the sources' public keys, as `<source>.pub`"
    )
    example = intake_commands.add_parser(
        "example", help="write a made-up deposit, and the catalogue that declares its source"
    )
    example.add_argument("--out", type=Path, required=True, help="directory to write them to")
    example.add_argument(
        "--patients", type=int, default=50, help="how many made-up patients (default 50)"
    )
    example.add_argument(
        "--seed", type=int, default=1, help="the same seed makes the same patients (default 1)"
    )

    administration_command = commands.add_parser(
        "administration", help="see who administers the servers and how they get in"
    )
    administration_commands = administration_command.add_subparsers(
        dest="action", required=True, metavar="ACTION"
    )
    access = administration_commands.add_parser(
        "access", help="print who may administer the servers and how they get in, as JSON"
    )
    with_inventory(access)

    pki = commands.add_parser("pki", help="keep a site's root certificate authority")
    pki_commands = pki.add_subparsers(dest="action", required=True, metavar="ACTION")

    def with_root(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--dir", type=Path, required=True, help="directory that holds the root authority"
        )
        command.add_argument(
            "--passphrase-file",
            type=Path,
            required=True,
            help="file whose content seals the root key",
        )

    root = pki_commands.add_parser(
        "root", help="create the site's root authority, on the administrators' side"
    )
    with_root(root)
    root.add_argument("--site", required=True, help="short name of the site, for the certificate")
    issuer = pki_commands.add_parser(
        "issuer", help="sign the issuing authority's certificate request with the root"
    )
    with_root(issuer)
    issuer.add_argument(
        "--request",
        type=Path,
        required=True,
        help="the certificate request, in PEM; `-` reads it from standard input",
    )
    emergency_key = pki_commands.add_parser(
        "emergency-key",
        help="make the emergency SSH authority beside the root, once; print its public key",
    )
    with_root(emergency_key)
    emergency = pki_commands.add_parser(
        "emergency",
        help="sign an emergency SSH certificate for a declared administrator, offline",
    )
    with_root(emergency)
    with_inventory(emergency)
    emergency.add_argument("--name", required=True, help="the administrator's account name")
    emergency.add_argument(
        "--public-key",
        type=Path,
        required=True,
        help="the administrator's OpenSSH public key",
    )
    emergency.add_argument(
        "--out",
        type=Path,
        help="where to write the certificate (default: beside the key, where ssh looks for it)",
    )
    emergency.add_argument(
        "--minutes",
        type=int,
        default=int(EMERGENCY_LIFETIME.total_seconds() // 60),
        help="how long the certificate lives "
        f"(default {int(EMERGENCY_LIFETIME.total_seconds() // 60)}, "
        f"at most {int(LONGEST_EMERGENCY.total_seconds() // 60)})",
    )
    return parser


def _load(arguments: argparse.Namespace) -> Registry:
    try:
        return load_registry(arguments.registry, arguments.framework)
    except RegistryError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        raise _CannotRunError from error


def _read_runs(paths: list[Path]) -> list[EvidenceRun]:
    try:
        return [read_run(path) for path in paths]
    except EvidenceError as error:
        print(error, file=sys.stderr)
        raise _CannotRunError from error


def _registry_check(arguments: argparse.Namespace) -> int:
    try:
        registry = load_registry(arguments.registry, arguments.framework)
    except RegistryError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return FOUND_PROBLEMS
    problems = check_test_references(registry, arguments.project_root)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return FOUND_PROBLEMS
    print(f"{registry.framework.id}: {len(registry.points)} points, registry is valid")
    return OK


def _registry_stats(arguments: argparse.Namespace) -> int:
    stats = count(_load(arguments))
    print(render_markdown(stats) if arguments.markdown else render_text(stats), end="")
    return OK


def _gate(arguments: argparse.Namespace) -> int:
    registry = _load(arguments)
    runs = _read_runs(arguments.evidence)
    scopes = frozenset(ProofScope) if arguments.release else frozenset(run.scope for run in runs)
    try:
        violations = gate(registry, runs, scopes=scopes, release=arguments.release)
    except EvidenceError as error:
        print(error, file=sys.stderr)
        return CANNOT_RUN
    for violation in violations:
        print(violation, file=sys.stderr)
    kind = "release" if arguments.release else "change"
    if violations:
        print(f"gate refused the {kind}: {len(violations)} violation(s)", file=sys.stderr)
        return FOUND_PROBLEMS
    print(f"gate passed for the {kind}")
    return OK


def _audit(arguments: argparse.Namespace) -> int:
    registry = _load(arguments)
    runs = _read_runs(arguments.evidence)
    site = None
    if arguments.site is not None:
        try:
            site = load_site(arguments.site, registry)
        except SiteError as error:
            for problem in error.problems:
                print(problem, file=sys.stderr)
            return CANNOT_RUN
    try:
        dossier = build_dossier(
            registry,
            runs,
            site,
            generated_at=now(),
            product_version=__version__,
            exports=_exports(arguments),
        )
        written = write_dossier(dossier, arguments.out)
    except (EvidenceError, DossierError) as error:
        print(error, file=sys.stderr)
        return CANNOT_RUN
    summary = Counter(item.label for item in dossier.assessments)
    counts = ", ".join(f"{label}: {number}" for label, number in summary.most_common())
    print(f"{len(written)} files written to {arguments.out} ({counts})")
    if dossier.demonstration:
        print(
            "a demonstration: its deployment proofs ran on the lab, "
            "and it says nothing about any establishment"
        )
    return OK


def _topology(arguments: argparse.Namespace) -> Topology:
    try:
        return read_topology(arguments.inventory)
    except InventoryError as error:
        print(error, file=sys.stderr)
        raise _CannotRunError from error


def _exports(arguments: argparse.Namespace) -> dict[Export, dict[str, str]]:
    """What the platform attaches to a dossier by itself, and from the site's own files."""
    exports = {
        Export.ENTITLEMENT_PROFILES: {
            "profils-d-habilitation.md": render_profiles(platform_profiles())
        },
        Export.DATA_DICTIONARY: {
            "dictionnaire-des-donnees.md": render_dictionary(platform_dictionary())
        },
    }
    if arguments.sources is not None:
        catalogue = render_catalogue(_catalogue(arguments))
        exports[Export.SOURCE_CATALOGUE] = {"catalogue-des-sources.md": catalogue}
    if arguments.inventory is not None:
        matrix, topology = platform_matrix(), _topology(arguments)
        exports[Export.FLOW_MATRIX] = {"matrice-de-flux.md": render_flow_table(matrix, topology)}
        exports[Export.HOST_RULESETS] = {
            f"{host.name}.nft": render_nftables(matrix, topology, host.name)
            for host in topology.hosts
        }
    return exports


def _bundle(arguments: argparse.Namespace) -> int:
    bundle(arguments.out)
    return OK


def _network_rules(arguments: argparse.Namespace) -> int:
    topology = _topology(arguments)
    try:
        ruleset = render_nftables(platform_matrix(), topology, arguments.host)
    except KeyError:
        print(f"`{arguments.host}` is not a host of the platform", file=sys.stderr)
        return CANNOT_RUN
    print(ruleset, end="")
    return OK


def _network_flows(arguments: argparse.Namespace) -> int:
    print(render_flow_table(platform_matrix(), _topology(arguments)), end="")
    return OK


def _entitlements_profiles(_arguments: argparse.Namespace) -> int:
    print(render_profiles(platform_profiles()), end="")
    return OK


def _identity_realm(arguments: argparse.Namespace) -> int:
    if not URL.fullmatch(arguments.reidentification):
        print("--reidentification: expected https:// and a name, no more", file=sys.stderr)
        return CANNOT_RUN
    # The realm holds the password policy, rules about passwords, and never a password.
    print(render_realm(platform_profiles(), arguments.reidentification), end="")
    return OK


def _reidentification_officer(arguments: argparse.Namespace) -> int:
    try:
        Mail.model_validate_json(sys.stdin.read())
    except ValidationError as error:
        # An address may be wrong in it: which field, and not what it holds.
        where = sorted({".".join(map(str, item["loc"])) or "JSON" for item in error.errors()})
        print(f"not written as it should be: {', '.join(where)}", file=sys.stderr)
        return FOUND_PROBLEMS
    if arguments.root is not None:
        try:
            ssl.create_default_context(cafile=str(arguments.root))
        except OSError:
            print(f"{arguments.root}: holds no certificate that can be read", file=sys.stderr)
            return FOUND_PROBLEMS
    return OK


def _identity_client_drift(_arguments: argparse.Namespace) -> int:
    try:
        asked = json.load(sys.stdin)
        wanted, held = asked["wanted"], asked["held"]
        if not (isinstance(wanted, dict) and isinstance(held, dict)):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        print("standard input is not a client as `wanted` and as `held`, in JSON", file=sys.stderr)
        return CANNOT_RUN
    print(json.dumps(client_drift(wanted, held)))
    return OK


def _identity_directory(arguments: argparse.Namespace) -> int:
    print(render_directory(*_site(arguments), REALM), end="")
    return OK


def _identity_directory_drift(arguments: argparse.Namespace) -> int:
    inventory, topology = _site(arguments)
    try:
        held = json.load(sys.stdin)
    except ValueError:
        print(
            "standard input is not the provider's JSON representation of a component",
            file=sys.stderr,
        )
        return CANNOT_RUN
    print(json.dumps(drift(inventory, topology, held)))
    return OK


def _identity_temporary_password(arguments: argparse.Namespace) -> int:
    try:
        hand_over(arguments.out, temporary_password())
    except OSError as error:
        print(f"cannot write {arguments.out}: {error.strerror}", file=sys.stderr)
        return CANNOT_RUN
    print(f"temporary password written to {arguments.out}, readable by you alone")
    return OK


def _catalogue(arguments: argparse.Namespace) -> Catalogue:
    try:
        return load_catalogue(arguments.sources, platform_dictionary())
    except CatalogueError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        raise _CannotRunError from error


def _intake_dictionary(_arguments: argparse.Namespace) -> int:
    print(render_dictionary(platform_dictionary()), end="")
    return OK


def _intake_sources(arguments: argparse.Namespace) -> int:
    print(render_catalogue(_catalogue(arguments)), end="")
    return OK


def _intake_check(arguments: argparse.Namespace) -> int:
    checked = check_deposit(
        arguments.deposit, platform_dictionary(), _catalogue(arguments), datetime.now(UTC)
    )
    report = checked.report
    print(report.model_dump_json(indent=2) if arguments.json else render_report(report).rstrip())
    return OK if report.accepted else FOUND_PROBLEMS


def _intake_doors(arguments: argparse.Namespace) -> int:
    catalogue = _catalogue(arguments) if arguments.sources is not None else None
    try:
        print(render_doors(catalogue, arguments.keys), end="")
    except DoorsError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return CANNOT_RUN
    return OK


def _intake_example(arguments: argparse.Namespace) -> int:
    if arguments.patients < 1:
        print("a deposit holds at least one patient", file=sys.stderr)
        return CANNOT_RUN
    try:
        folder = write_example(
            arguments.out,
            platform_dictionary(),
            patients=arguments.patients,
            seed=arguments.seed,
            extracted_at=now(),
        )
    except OSError as error:
        print(f"cannot write to {arguments.out}: {error.strerror}", file=sys.stderr)
        return CANNOT_RUN
    print(f"made-up deposit written to {folder}")
    print(f"check it with: eds intake check {folder} --sources {arguments.out / SOURCES}")
    return OK


def _projects(arguments: argparse.Namespace) -> int:
    today = now().date()
    try:
        print(render_projects(load_projects(arguments.file, today), today), end="")
    except ProjectsError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return CANNOT_RUN
    return OK


def _site(arguments: argparse.Namespace) -> tuple[dict[str, Any], Topology]:
    """The site's inventory as Ansible reads it, and its checked topology."""
    try:
        inventory = read_inventory(arguments.inventory)
    except InventoryError as error:
        print(error, file=sys.stderr)
        raise _CannotRunError from error
    return inventory, from_inventory(inventory, platform_matrix())


def _administration_access(arguments: argparse.Namespace) -> int:
    print(render_administration(*_site(arguments)), end="")
    return OK


def _pki_emergency_key(arguments: argparse.Namespace) -> int:
    passphrase = read_passphrase(arguments.passphrase_file)
    print(create_emergency_key(arguments.dir, passphrase).read_text(encoding="ascii"), end="")
    return OK


def _pki_emergency(arguments: argparse.Namespace) -> int:
    passphrase = read_passphrase(arguments.passphrase_file)
    inventory, topology = _site(arguments)
    declared = {entry["name"] for entry in administration(inventory, topology)["administrators"]}
    if arguments.name not in declared:
        raise PkiError(f"`{arguments.name}` is not an administrator the site declares")
    try:
        public_key = arguments.public_key.read_bytes()
    except OSError as error:
        raise PkiError(f"cannot read {arguments.public_key}: {error.strerror}") from error
    certificate = emergency_certificate(
        arguments.dir,
        passphrase,
        principal=arguments.name,
        public_key=public_key,
        allowed_from=sources(topology),
        lifetime=timedelta(minutes=arguments.minutes),
        now=now(),
    )
    stem = arguments.public_key.name.removesuffix(".pub")
    written = arguments.out or arguments.public_key.with_name(f"{stem}-cert.pub")
    try:
        written.write_bytes(certificate)
    except OSError as error:
        raise PkiError(f"cannot write {written}: {error.strerror}") from error
    print(f"emergency certificate for `{arguments.name}`: {written}")
    print(f"it lives {arguments.minutes} minutes; every server logs its use as an emergency")
    return OK


def _pki_root(arguments: argparse.Namespace) -> int:
    passphrase = read_passphrase(arguments.passphrase_file)
    certificate = create_root(arguments.dir, passphrase, arguments.site, now=now())
    print(f"root authority created: {certificate}")
    print(f"keep {arguments.dir / ROOT_KEY} and its passphrase offline once the site is deployed")
    return OK


def _pki_issuer(arguments: argparse.Namespace) -> int:
    passphrase = read_passphrase(arguments.passphrase_file)
    try:
        from_stdin = str(arguments.request) == "-"
        request = sys.stdin.buffer.read() if from_stdin else arguments.request.read_bytes()
    except OSError as error:
        raise PkiError(f"cannot read the request {arguments.request}: {error.strerror}") from error
    certificate = sign_issuer(arguments.dir, passphrase, request, now=now())
    print(certificate.decode("ascii"), end="")
    return OK


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    handlers = {
        ("registry", "check"): _registry_check,
        ("registry", "stats"): _registry_stats,
        ("gate", None): _gate,
        ("audit", None): _audit,
        ("bundle", None): _bundle,
        ("network", "rules"): _network_rules,
        ("network", "flows"): _network_flows,
        ("entitlements", "profiles"): _entitlements_profiles,
        ("identity", "realm"): _identity_realm,
        ("identity", "client-drift"): _identity_client_drift,
        ("identity", "directory"): _identity_directory,
        ("identity", "directory-drift"): _identity_directory_drift,
        ("identity", "temporary-password"): _identity_temporary_password,
        ("reidentification", "officer"): _reidentification_officer,
        ("intake", "dictionary"): _intake_dictionary,
        ("intake", "sources"): _intake_sources,
        ("intake", "check"): _intake_check,
        ("intake", "doors"): _intake_doors,
        ("intake", "example"): _intake_example,
        ("projects", None): _projects,
        ("administration", "access"): _administration_access,
        ("pki", "root"): _pki_root,
        ("pki", "issuer"): _pki_issuer,
        ("pki", "emergency-key"): _pki_emergency_key,
        ("pki", "emergency"): _pki_emergency,
    }
    handler = handlers[(arguments.command, getattr(arguments, "action", None))]
    try:
        return handler(arguments)
    except TopologyError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return FOUND_PROBLEMS
    except PkiError as error:
        print(error, file=sys.stderr)
        return CANNOT_RUN
    except (AdministrationError, DirectoryError) as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return FOUND_PROBLEMS
    except _CannotRunError:
        return CANNOT_RUN
