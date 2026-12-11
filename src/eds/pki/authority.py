"""A site's root authority, kept on the administrators' side.

The root key never reaches a host of the platform. It signs one thing: the
certificate of the issuing authority, whose key is generated on the host that
runs it and never leaves that host. Once that is done the root key belongs
offline, until the issuing authority has to be replaced.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT_KEY = "root_ca.key"
ROOT_CERTIFICATE = "root_ca.crt"
ROOT_LIFETIME = timedelta(days=3653)  # ten years
ISSUER_LIFETIME = timedelta(days=1826)  # five years
# Clocks differ a little between machines: a certificate is valid slightly before it is made.
BACKDATE = timedelta(minutes=5)
SHORTEST_PASSPHRASE = 20
# The curves an issuing authority's key may use.
ISSUER_CURVES = (ec.SECP256R1, ec.SECP384R1)
USAGE = x509.KeyUsage(
    digital_signature=False,
    content_commitment=False,
    key_encipherment=False,
    data_encipherment=False,
    key_agreement=False,
    key_cert_sign=True,
    crl_sign=True,
    encipher_only=False,
    decipher_only=False,
)


class PkiError(Exception):
    """The root authority cannot do what was asked; the message says why."""


def read_passphrase(source: Path) -> bytes:
    try:
        passphrase = source.read_bytes().strip()
    except OSError as error:
        raise PkiError(f"cannot read the passphrase file {source}: {error.strerror}") from error
    if len(passphrase) < SHORTEST_PASSPHRASE:
        raise PkiError(
            f"the passphrase in {source} is shorter than {SHORTEST_PASSPHRASE} characters"
        )
    return passphrase


def create_root(directory: Path, passphrase: bytes, site: str, *, now: datetime) -> Path:
    """Create the site's root key and certificate; never replaces an existing root."""
    key_file, certificate_file = directory / ROOT_KEY, directory / ROOT_CERTIFICATE
    for existing in (key_file, certificate_file):
        if existing.exists():
            raise PkiError(f"{existing} exists: a root authority is never replaced in place")
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"EDS Blueprint Root CA ({site})")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - BACKDATE)
        .not_valid_after(now + ROOT_LIFETIME)
        # One level below the root: the issuing authority, which signs no other authority.
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(USAGE, critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA384())
    )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    sealed = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase),
    )
    # Created unreadable by anyone else, rather than narrowed after the key is on disk.
    with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(sealed)
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return certificate_file


def sign_issuer(directory: Path, passphrase: bytes, request: bytes, *, now: datetime) -> bytes:
    """The issuing authority's certificate, for the key that made this signing request."""
    root, key = _load_root(directory, passphrase)
    try:
        csr = x509.load_pem_x509_csr(request)
    except ValueError as error:
        raise PkiError("the signing request is not a PEM certificate request") from error
    if not csr.is_signature_valid:
        raise PkiError("the signing request is not signed by the key it presents")
    public_key = csr.public_key()
    if not isinstance(public_key, ec.EllipticCurvePublicKey) or not isinstance(
        public_key.curve, ISSUER_CURVES
    ):
        raise PkiError("the issuing authority's key must be an EC key on P-256 or P-384")
    if now >= root.not_valid_after_utc:
        raise PkiError(f"the root certificate expired on {root.not_valid_after_utc:%Y-%m-%d}")
    certificate = (
        x509.CertificateBuilder()
        .subject_name(csr.subject)
        .issuer_name(root.subject)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - BACKDATE)
        .not_valid_after(min(now + ISSUER_LIFETIME, root.not_valid_after_utc))
        # It signs servers' certificates only, never another authority.
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(USAGE, critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False
        )
        .sign(key, hashes.SHA384())
    )
    return certificate.public_bytes(serialization.Encoding.PEM)


def _load_root(
    directory: Path, passphrase: bytes
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    try:
        sealed = (directory / ROOT_KEY).read_bytes()
        root = x509.load_pem_x509_certificate((directory / ROOT_CERTIFICATE).read_bytes())
    except OSError as error:
        raise PkiError(f"no root authority in {directory}: {error.strerror}") from error
    try:
        key = serialization.load_pem_private_key(sealed, passphrase)
    except (ValueError, TypeError) as error:
        raise PkiError("the passphrase does not open the root key") from error
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise PkiError("the root key is not the one this platform creates")
    try:
        root.verify_directly_issued_by(root)
    except (ValueError, TypeError, InvalidSignature) as error:
        raise PkiError("the root certificate is not self-signed") from error
    if root.public_key() != key.public_key():
        raise PkiError("the root key and the root certificate do not go together")
    return root, key
