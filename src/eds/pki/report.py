"""What the TLS services of a site were seen to negotiate, written up for the dossier."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa

# How an offer the policy forbids ended, in the words of the report.
OFFERS = {
    "refused": "refusée",
    "accepted": "acceptée",
    "not offered": "non vérifiable depuis ce serveur",
}


@dataclass(frozen=True)
class TlsService:
    """One listening TLS port, as its own host saw it answer."""

    name: str
    # Each protocol negotiated, with the suite chosen.
    negotiated: tuple[tuple[str, str], ...]
    # How offers the policy forbids ended: `refused`, `accepted` or `not offered`.
    old_protocols: str
    other_suites: str
    groups: tuple[str, ...]
    chain: tuple[x509.Certificate, ...]


def _key(certificate: x509.Certificate) -> str:
    key = certificate.public_key()
    if isinstance(key, ec.EllipticCurvePublicKey):
        return f"clé sur la courbe {key.curve.name} ({key.key_size} bits)"
    if isinstance(key, rsa.RSAPublicKey):
        return f"clé RSA de {key.key_size} bits"
    return f"clé {type(key).__name__}"


def _certificate(certificate: x509.Certificate) -> str:
    digest = certificate.signature_hash_algorithm
    signed = f"signé avec {digest.name}" if digest is not None else "signé sans condensat séparé"
    return (
        f"`{certificate.subject.rfc4514_string()}` : {_key(certificate)}, {signed}, "
        f"valable jusqu'au {certificate.not_valid_after_utc:%Y-%m-%d %H:%M} UTC"
    )


def render_tls_report(services: Sequence[TlsService], *, observed_at: datetime) -> str:
    lines = [
        "# Relevé des paramètres TLS",
        "",
        "Chaque port TLS en écoute a été interrogé depuis son propre serveur, "
        f"le {observed_at:%Y-%m-%d à %H:%M} UTC.",
    ]
    for service in services:
        negotiated = " ; ".join(f"{suite} en {protocol}" for protocol, suite in service.negotiated)
        lines += [
            "",
            f"## `{service.name}`",
            "",
            f"- Négocié : {negotiated}",
            f"- Offre de TLS 1.0 ou 1.1 : {OFFERS[service.old_protocols]}",
            f"- Offre de suites hors politique en TLS 1.2 : {OFFERS[service.other_suites]}",
            f"- Groupes d'échange de clés acceptés : {', '.join(service.groups)}",
            "- Certificats présentés :",
            *(f"  - {_certificate(certificate)}" for certificate in service.chain),
        ]
    lines.append("")
    return "\n".join(lines)
