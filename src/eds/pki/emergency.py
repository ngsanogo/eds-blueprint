"""The emergency way in: SSH certificates signed offline, beside the site's root.

Administrators get their certificates from the platform's authority, once the
identity provider has let them in. Both run on the services host: when it is
down, sealed after a restart, or its certificates have lapsed, nobody could
reach any server to mend it. The emergency authority is for that case only.

Its key is made with the root's, sealed by the same passphrase, and stays
with it on the administrators' side: every server trusts it, no server holds
it. A certificate it signs names one declared administrator, says in its
identifier that it is an emergency one and when it was made, lives one hour
unless asked for less (four at most), and is accepted from the same places
as an ordinary one. Every server writes that identifier in its journal when
the certificate is used, hence in the trace store.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.serialization import ssh

from eds.administration.administrators import ACCOUNT_NAME, PERMISSIONS
from eds.pki.authority import BACKDATE, PkiError

EMERGENCY_KEY = "ssh_emergency_ca.key"
EMERGENCY_PUBLIC_KEY = "ssh_emergency_ca.pub"
EMERGENCY_LIFETIME = timedelta(hours=1)
LONGEST_EMERGENCY = timedelta(hours=4)
# The identifier every server logs for a certificate of this authority starts so.
EMERGENCY_PREFIX = "emergency"
COMMENT = "EDS Blueprint emergency SSH authority"


def create_emergency_key(directory: Path, passphrase: bytes) -> Path:
    """Make the emergency authority's key beside the root, once; its public key's path.

    Running it again leaves an existing key as it is and says where its public key is.
    """
    key_file, public_file = directory / EMERGENCY_KEY, directory / EMERGENCY_PUBLIC_KEY
    if key_file.exists():
        if not public_file.exists():
            public_file.write_bytes(_public_line(_load_key(directory, passphrase)))
        return public_file
    if not directory.is_dir():
        raise PkiError(f"no root authority in {directory}: make it first")
    key = ed25519.Ed25519PrivateKey.generate()
    sealed = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase),
    )
    with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(sealed)
    public_file.write_bytes(_public_line(key))
    return public_file


def emergency_certificate(
    directory: Path,
    passphrase: bytes,
    *,
    principal: str,
    public_key: bytes,
    allowed_from: tuple[str, ...],
    lifetime: timedelta,
    now: datetime,
) -> bytes:
    """An emergency certificate for one administrator's public key, as an OpenSSH line."""
    if not ACCOUNT_NAME.fullmatch(principal):
        raise PkiError(f"`{principal}` is not an administrator's account name")
    if not timedelta(minutes=1) <= lifetime <= LONGEST_EMERGENCY:
        raise PkiError(
            f"an emergency certificate lives a minute to "
            f"{int(LONGEST_EMERGENCY.total_seconds()) // 3600} hours, not {lifetime}"
        )
    if not allowed_from:
        raise PkiError("an emergency certificate must say where it may be shown from")
    try:
        held = ssh.load_ssh_public_key(public_key)
    except (ValueError, UnsupportedAlgorithm) as error:
        raise PkiError("the public key is not an OpenSSH public key") from error
    if not isinstance(held, ed25519.Ed25519PublicKey | ec.EllipticCurvePublicKey):
        raise PkiError("the public key must be an Ed25519 or ECDSA key")
    key = _load_key(directory, passphrase)
    builder = (
        ssh.SSHCertificateBuilder()
        .public_key(held)
        .serial(secrets.randbits(64))
        .type(ssh.SSHCertificateType.USER)
        .key_id(f"{EMERGENCY_PREFIX} {principal} {now:%Y-%m-%dT%H:%M:%SZ}".encode())
        .valid_principals([principal.encode()])
        .valid_after(int((now - BACKDATE).timestamp()))
        .valid_before(int((now + lifetime).timestamp()))
        .add_critical_option(b"source-address", ",".join(allowed_from).encode())
    )
    for permission in PERMISSIONS:
        builder = builder.add_extension(permission.encode(), b"")
    return builder.sign(key).public_bytes() + b"\n"


def _public_line(key: ed25519.Ed25519PrivateKey) -> bytes:
    line = key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )
    return line + f" {COMMENT}\n".encode()


def _load_key(directory: Path, passphrase: bytes) -> ed25519.Ed25519PrivateKey:
    try:
        sealed = (directory / EMERGENCY_KEY).read_bytes()
    except OSError as error:
        raise PkiError(f"no emergency authority in {directory}: {error.strerror}") from error
    try:
        key = serialization.load_pem_private_key(sealed, passphrase)
    except (ValueError, TypeError) as error:
        raise PkiError("the passphrase does not open the emergency authority's key") from error
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        raise PkiError("the emergency authority's key is not the one this platform creates")
    return key
