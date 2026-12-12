"""Who deployment lets in to deposit."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from eds.cli import main
from eds.database import DATABASES
from eds.intake.dictionary import platform_dictionary
from eds.intake.doors import DoorsError, doors
from eds.intake.example import SOURCE, example_catalogue
from eds.intake.sources import load_catalogue
from eds.network.matrix import Channel, Zone, platform_matrix


def public(key: Any) -> str:
    written: bytes = key.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH)
    return written.decode("ascii")


ED25519 = public(ed25519.Ed25519PrivateKey.generate())
P256 = public(ec.generate_private_key(ec.SECP256R1()))


def site(tmp_path: Path, key: str | None = ED25519, source: str = SOURCE) -> tuple[Path, Path]:
    """A site's catalogue and the directory its sources' public keys are handed over in."""
    declared = example_catalogue(platform_dictionary())
    declared["sources"][0]["id"] = source
    tmp_path.mkdir(exist_ok=True)
    sources, keys = tmp_path / "sources.yaml", tmp_path / "keys"
    sources.write_text(yaml.safe_dump(declared), encoding="utf-8")
    keys.mkdir()
    if key is not None:
        (keys / f"{source}.pub").write_text(f"{key}\n", encoding="utf-8")
    return sources, keys


def let_in(sources: Path, keys: Path) -> dict[str, Any]:
    return doors(load_catalogue(sources, platform_dictionary()), keys)


def test_each_source_has_an_account_of_its_own_that_its_keys_open(tmp_path: Path) -> None:
    sources, keys = site(tmp_path, f"# since June\n{ED25519} extraction@example\n\n{P256}")
    given = let_in(sources, keys)
    assert given["sources"] == [
        {"source": SOURCE, "account": f"source-{SOURCE}", "keys": [ED25519, P256]}
    ]
    assert given["port"] == 2222


def test_a_site_without_a_source_yet_lets_nobody_in() -> None:
    assert doors(None, None)["sources"] == []


@pytest.mark.parametrize(
    ("key", "problem"),
    [
        (None, "cannot be read"),
        ("", "holds no key"),
        ("not a key", "is not an OpenSSH public key"),
        # What would let a source choose more than a key.
        (f'command="/bin/sh" {ED25519}', "is not an OpenSSH public key"),
        (f"cert-authority {ED25519}", "is not an OpenSSH public key"),
        ("ssh-dss AAAAB3NzaC1kc3M=", "is not an OpenSSH public key"),
        ("ssh-ed25519 AAAA", "is not a key that can be read"),
        (public(rsa.generate_private_key(65537, 2048)), "has 2048 bits, fewer than 3072"),
    ],
)
def test_a_key_the_rules_do_not_accept_is_refused(
    tmp_path: Path, key: str | None, problem: str
) -> None:
    with pytest.raises(DoorsError) as refused:
        let_in(*site(tmp_path, key))
    assert len(refused.value.problems) == 1
    assert problem in refused.value.problems[0]


def test_a_name_debian_would_not_take_is_refused(tmp_path: Path) -> None:
    with pytest.raises(DoorsError, match="longer than 25 characters"):
        let_in(*site(tmp_path, source="a" * 26))
    assert let_in(*site(tmp_path / "other", source="a" * 25))["sources"]


def _without_keys(sources: Path, _: Path) -> list[str]:
    return ["--sources", str(sources)]


def _whole(sources: Path, keys: Path) -> list[str]:
    return ["--sources", str(sources), "--keys", str(keys)]


@pytest.mark.parametrize(
    ("asked", "answer", "said"),
    [(_whole, 0, ""), (_without_keys, 2, "no directory of public keys is given")],
)
def test_deployment_asks_the_command(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    asked: Callable[[Path, Path], list[str]],
    answer: int,
    said: str,
) -> None:
    assert main(["intake", "doors", *asked(*site(tmp_path))]) == answer
    written = capsys.readouterr()
    assert said in written.err
    if answer == 0:
        assert json.loads(written.out)["group"] == "eds-blueprint-sources"


def test_files_are_the_only_way_in_for_data() -> None:
    """Nothing the product ships takes patients' data in by hand: no flow leads to such a form.

    From outside, the zones that hold data are reached by administrators
    through the bastion, by sources that deposit files, and by the restricted
    team that looks identities up, whose account writes requests and changes
    nobody's data; the warehouse is reached by the intake zone, and by nobody
    else.
    """
    matrix = platform_matrix()
    outside = {external.id for external in matrix.externals}
    holding = {Zone.INTAKE, Zone.NOMINATIVE, Zone.WAREHOUSE}
    entering = [flow for flow in matrix.flows if flow.destination in holding]
    assert [(flow.source, flow.destination, flow.channel) for flow in entering] == [
        ("source-systems", Zone.INTAKE, Channel.SSH),
        (Zone.INTAKE, Zone.NOMINATIVE, Channel.TLS),
        (Zone.INTAKE, Zone.WAREHOUSE, Channel.TLS),
        ("workstations", Zone.INTAKE, Channel.TLS),
    ]
    assert {flow.id for flow in entering if flow.source in outside} == {
        "deposits",
        "reidentification",
    }
    # What that team's door signs in as, where the identities are and nowhere else.
    assert DATABASES["nominative"].asked_by not in (None, DATABASES["nominative"].fed_by)
    assert DATABASES["warehouse"].asked_by is None
    everywhere = [flow.id for flow in matrix.flows if flow.destination == "platform"]
    assert everywhere == ["administration"]
