from __future__ import annotations

import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.hazmat.primitives.serialization import ssh

from eds.administration.administrators import DECLARED, PERMISSIONS
from eds.cli import CANNOT_RUN, OK, main
from eds.pki.authority import BACKDATE, PkiError, create_root
from eds.pki.emergency import (
    EMERGENCY_KEY,
    EMERGENCY_LIFETIME,
    EMERGENCY_PUBLIC_KEY,
    LONGEST_EMERGENCY,
    create_emergency_key,
    emergency_certificate,
)
from tests.support import ADMINISTRATORS, inventory_file

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
PASSPHRASE = b"a made-up passphrase for tests"
FROM = ("192.0.2.1/32", "192.0.2.10/32")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    create_root(tmp_path / "pki", PASSPHRASE, "lab", now=NOW)
    create_emergency_key(tmp_path / "pki", PASSPHRASE)
    return tmp_path / "pki"


def public_key(held: ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey | None = None) -> bytes:
    held = held or ed25519.Ed25519PrivateKey.generate()
    return held.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )


def signed(root: Path, **changed: object) -> ssh.SSHCertificate:
    asked: dict[str, object] = {
        "principal": "alice-martin",
        "public_key": public_key(),
        "allowed_from": FROM,
        "lifetime": EMERGENCY_LIFETIME,
        "now": NOW,
    } | changed
    line = emergency_certificate(root, PASSPHRASE, **asked)  # type: ignore[arg-type]
    return ssh.load_ssh_public_identity(line)  # type: ignore[return-value]


def test_the_emergency_key_is_sealed_beside_the_root(root: Path) -> None:
    sealed = (root / EMERGENCY_KEY).read_bytes()
    assert b"ENCRYPTED PRIVATE KEY" in sealed
    assert stat.S_IMODE((root / EMERGENCY_KEY).stat().st_mode) == 0o600
    with pytest.raises(TypeError):
        serialization.load_pem_private_key(sealed, None)
    published = (root / EMERGENCY_PUBLIC_KEY).read_text(encoding="ascii")
    assert published.startswith("ssh-ed25519 ")
    assert "emergency" in published


def test_the_emergency_key_is_made_once(root: Path) -> None:
    before = (root / EMERGENCY_KEY).read_bytes()
    (root / EMERGENCY_PUBLIC_KEY).unlink()
    create_emergency_key(root, PASSPHRASE)
    assert (root / EMERGENCY_KEY).read_bytes() == before
    assert (root / EMERGENCY_PUBLIC_KEY).read_text(encoding="ascii").startswith("ssh-ed25519 ")


def test_there_is_no_emergency_key_without_a_root(tmp_path: Path) -> None:
    with pytest.raises(PkiError, match="no root authority"):
        create_emergency_key(tmp_path / "absent", PASSPHRASE)


def test_an_emergency_certificate_names_one_administrator_and_says_it_is_one(root: Path) -> None:
    certificate = signed(root)
    assert certificate.type is ssh.SSHCertificateType.USER
    assert certificate.valid_principals == [b"alice-martin"]
    assert certificate.key_id == b"emergency alice-martin 2026-12-10T09:00:00Z"
    certificate.verify_cert_signature()
    published = ssh.load_ssh_public_key((root / EMERGENCY_PUBLIC_KEY).read_bytes())
    assert certificate.signature_key() == published


def test_an_emergency_certificate_lives_an_hour_unless_asked_less(root: Path) -> None:
    certificate = signed(root)
    assert certificate.valid_after == int((NOW - BACKDATE).timestamp())
    assert certificate.valid_before == int((NOW + EMERGENCY_LIFETIME).timestamp())
    assert timedelta(hours=1) == EMERGENCY_LIFETIME
    shorter = signed(root, lifetime=timedelta(minutes=10))
    assert shorter.valid_before == int((NOW + timedelta(minutes=10)).timestamp())


def test_it_opens_what_an_ordinary_certificate_opens_and_from_the_same_places(root: Path) -> None:
    certificate = signed(root)
    assert set(certificate.extensions) == {permission.encode() for permission in PERMISSIONS}
    assert certificate.critical_options == {b"source-address": b"192.0.2.1/32,192.0.2.10/32"}


@pytest.mark.parametrize(
    ("changed", "said"),
    [
        ({"lifetime": LONGEST_EMERGENCY + timedelta(seconds=1)}, "a minute to 4 hours"),
        ({"lifetime": timedelta(seconds=30)}, "a minute to 4 hours"),
        ({"principal": "root user"}, "not an administrator's account name"),
        ({"allowed_from": ()}, "where it may be shown from"),
        ({"public_key": b"not a key"}, "not an OpenSSH public key"),
        (
            {
                "public_key": public_key(
                    rsa.generate_private_key(public_exponent=65537, key_size=2048)
                )
            },
            "Ed25519 or ECDSA",
        ),
    ],
)
def test_an_emergency_certificate_outside_its_bounds_is_refused(
    root: Path, changed: dict[str, object], said: str
) -> None:
    with pytest.raises(PkiError, match=said):
        signed(root, **changed)


def test_the_passphrase_must_open_the_emergency_key(root: Path) -> None:
    with pytest.raises(PkiError, match="does not open"):
        emergency_certificate(
            root,
            b"another made-up passphrase",
            principal="alice-martin",
            public_key=public_key(),
            allowed_from=FROM,
            lifetime=EMERGENCY_LIFETIME,
            now=NOW,
        )


def test_the_commands_make_the_key_and_sign_for_a_declared_administrator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    passphrase = tmp_path / "passphrase"
    passphrase.write_bytes(PASSPHRASE)
    pki = tmp_path / "pki"
    create_root(pki, PASSPHRASE, "lab", now=NOW)
    root = ["--dir", str(pki), "--passphrase-file", str(passphrase)]
    assert main(["pki", "emergency-key", *root]) == OK
    assert capsys.readouterr().out.startswith("ssh-ed25519 ")

    site = inventory_file(tmp_path, variables={DECLARED: ADMINISTRATORS})
    key = tmp_path / "id_ed25519.pub"
    key.write_bytes(public_key())
    asked = [*root, "--inventory", str(site), "--public-key", str(key)]
    assert main(["pki", "emergency", *asked, "--name", "mallory"]) == CANNOT_RUN
    assert "not an administrator the site declares" in capsys.readouterr().err
    assert main(["pki", "emergency", *asked, "--name", "bruno-petit", "--minutes", "300"]) == (
        CANNOT_RUN
    )
    assert "a minute to 4 hours" in capsys.readouterr().err

    assert main(["pki", "emergency", *asked, "--name", "bruno-petit", "--minutes", "20"]) == OK
    assert "lives 20 minutes" in capsys.readouterr().out
    certificate = ssh.load_ssh_public_identity((tmp_path / "id_ed25519-cert.pub").read_bytes())
    assert isinstance(certificate, ssh.SSHCertificate)
    assert certificate.valid_principals == [b"bruno-petit"]
    assert certificate.critical_options == {b"source-address": b"192.0.2.1/32,192.0.2.10/32"}

    elsewhere = tmp_path / "emergency-cert.pub"
    assert (
        main(["pki", "emergency", *asked, "--name", "bruno-petit", "--out", str(elsewhere)]) == OK
    )
    assert str(elsewhere) in capsys.readouterr().out
    written = ssh.load_ssh_public_identity(elsewhere.read_bytes())
    assert isinstance(written, ssh.SSHCertificate)
    assert written.key_id.startswith(b"emergency ")
    unwritable = tmp_path / "missing" / "cert.pub"
    assert main(
        ["pki", "emergency", *asked, "--name", "bruno-petit", "--out", str(unwritable)]
    ) == (CANNOT_RUN)
    assert "cannot write" in capsys.readouterr().err
