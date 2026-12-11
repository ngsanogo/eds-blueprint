from __future__ import annotations

import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.types import CertificateIssuerPrivateKeyTypes
from cryptography.x509.oid import NameOID

from eds.pki.authority import (
    ROOT_CERTIFICATE,
    ROOT_KEY,
    PkiError,
    create_root,
    read_passphrase,
    sign_issuer,
)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
PASSPHRASE = b"a made-up passphrase for tests"


def request(key: CertificateIssuerPrivateKeyTypes | None = None) -> bytes:
    key = key or ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EDS Blueprint Issuing CA (lab)")])
    csr = x509.CertificateSigningRequestBuilder().subject_name(name).sign(key, hashes.SHA256())
    return csr.public_bytes(serialization.Encoding.PEM)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    create_root(tmp_path / "pki", PASSPHRASE, "lab", now=NOW)
    return tmp_path / "pki"


def certificate(directory: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate((directory / ROOT_CERTIFICATE).read_bytes())


def test_the_root_is_an_authority_for_ten_years(root: Path) -> None:
    made = certificate(root)
    assert made.subject.rfc4514_string() == "CN=EDS Blueprint Root CA (lab)"
    assert made.issuer == made.subject
    constraints = made.extensions.get_extension_for_class(x509.BasicConstraints)
    assert constraints.critical
    assert (constraints.value.ca, constraints.value.path_length) == (True, 1)
    usage = made.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.key_cert_sign
    assert usage.crl_sign
    assert not usage.digital_signature
    assert made.not_valid_after_utc - NOW == timedelta(days=3653)
    assert made.not_valid_before_utc < NOW
    public_key = made.public_key()
    assert isinstance(public_key, ec.EllipticCurvePublicKey)
    assert public_key.curve.name == "secp384r1"
    assert isinstance(made.signature_hash_algorithm, hashes.SHA384)


def test_the_root_key_is_sealed_and_private(root: Path) -> None:
    key_file = root / ROOT_KEY
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    sealed = key_file.read_bytes()
    assert sealed.startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----")
    with pytest.raises(TypeError):
        serialization.load_pem_private_key(sealed, None)


def test_a_root_is_never_replaced(root: Path) -> None:
    before = (root / ROOT_CERTIFICATE).read_bytes()
    with pytest.raises(PkiError, match="a root authority is never replaced in place"):
        create_root(root, PASSPHRASE, "lab", now=NOW)
    (root / ROOT_KEY).unlink()
    with pytest.raises(PkiError, match=r"root_ca\.crt exists"):
        create_root(root, PASSPHRASE, "lab", now=NOW)
    assert (root / ROOT_CERTIFICATE).read_bytes() == before


def test_the_issuer_is_signed_by_the_root_and_signs_no_authority(root: Path) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    issuer = x509.load_pem_x509_certificate(sign_issuer(root, PASSPHRASE, request(key), now=NOW))
    issuer.verify_directly_issued_by(certificate(root))
    assert issuer.subject.rfc4514_string() == "CN=EDS Blueprint Issuing CA (lab)"
    assert issuer.public_key() == key.public_key()
    constraints = issuer.extensions.get_extension_for_class(x509.BasicConstraints)
    assert constraints.critical
    assert (constraints.value.ca, constraints.value.path_length) == (True, 0)
    assert issuer.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
    assert issuer.not_valid_after_utc - NOW == timedelta(days=1826)
    root_id = certificate(root).extensions.get_extension_for_class(x509.SubjectKeyIdentifier)
    authority = issuer.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier)
    assert authority.value.key_identifier == root_id.value.digest


def test_the_issuer_does_not_outlive_the_root(root: Path) -> None:
    late = NOW + timedelta(days=3000)
    issuer = x509.load_pem_x509_certificate(sign_issuer(root, PASSPHRASE, request(), now=late))
    assert issuer.not_valid_after_utc == certificate(root).not_valid_after_utc
    with pytest.raises(PkiError, match="the root certificate expired on 2036-12-10"):
        sign_issuer(root, PASSPHRASE, request(), now=NOW + timedelta(days=3654))


def test_a_request_the_root_should_not_sign_is_refused(root: Path) -> None:
    with pytest.raises(PkiError, match="not a PEM certificate request"):
        sign_issuer(root, PASSPHRASE, b"not a request", now=NOW)
    weak = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(PkiError, match="must be an EC key on P-256 or P-384"):
        sign_issuer(root, PASSPHRASE, request(weak), now=NOW)
    with pytest.raises(PkiError, match="must be an EC key on P-256 or P-384"):
        sign_issuer(root, PASSPHRASE, request(ec.generate_private_key(ec.SECP521R1())), now=NOW)
    forged = bytearray(x509.load_pem_x509_csr(request()).public_bytes(serialization.Encoding.DER))
    forged[-1] ^= 0xFF
    tampered = x509.load_der_x509_csr(bytes(forged)).public_bytes(serialization.Encoding.PEM)
    with pytest.raises(PkiError, match="not signed by the key it presents"):
        sign_issuer(root, PASSPHRASE, tampered, now=NOW)


def test_a_root_that_cannot_be_trusted_signs_nothing(root: Path, tmp_path: Path) -> None:
    with pytest.raises(PkiError, match="the passphrase does not open the root key"):
        sign_issuer(root, b"another passphrase entirely", request(), now=NOW)
    with pytest.raises(PkiError, match="no root authority in"):
        sign_issuer(tmp_path / "absent", PASSPHRASE, request(), now=NOW)

    other = tmp_path / "other"
    create_root(other, PASSPHRASE, "other", now=NOW)
    (root / ROOT_CERTIFICATE).write_bytes((other / ROOT_CERTIFICATE).read_bytes())
    with pytest.raises(PkiError, match="do not go together"):
        sign_issuer(root, PASSPHRASE, request(), now=NOW)

    issued = sign_issuer(other, PASSPHRASE, request(), now=NOW)
    (other / ROOT_CERTIFICATE).write_bytes(issued)
    with pytest.raises(PkiError, match="the root certificate is not self-signed"):
        sign_issuer(other, PASSPHRASE, request(), now=NOW)

    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (root / ROOT_KEY).write_bytes(
        rsa_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(PASSPHRASE),
        )
    )
    with pytest.raises(PkiError, match="not the one this platform creates"):
        sign_issuer(root, PASSPHRASE, request(), now=NOW)


def test_a_passphrase_is_read_from_a_file_and_must_be_long(tmp_path: Path) -> None:
    source = tmp_path / "passphrase"
    source.write_bytes(PASSPHRASE + b"\n")
    assert read_passphrase(source) == PASSPHRASE
    source.write_text("short\n", encoding="utf-8")
    with pytest.raises(PkiError, match="shorter than 20 characters"):
        read_passphrase(source)
    with pytest.raises(PkiError, match="cannot read the passphrase file"):
        read_passphrase(tmp_path / "absent")
