from __future__ import annotations

from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.asymmetric.types import CertificateIssuerPrivateKeyTypes
from cryptography.x509.oid import NameOID

from eds.pki.report import TlsService, render_tls_report

NOW = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)


def certificate(
    name: str, key: CertificateIssuerPrivateKeyTypes, digest: hashes.HashAlgorithm | None
) -> x509.Certificate:
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(NOW)
        .not_valid_after(NOW + timedelta(days=7))
        .sign(key, digest)  # type: ignore[arg-type]
    )


def test_the_report_says_what_each_service_negotiates_and_refuses() -> None:
    service = TlsService(
        name="svc:8443",
        negotiated=(
            ("TLSv1.3", "TLS_AES_128_GCM_SHA256"),
            ("TLSv1.2", "ECDHE-ECDSA-AES128-GCM-SHA256"),
        ),
        old_protocols="refused",
        other_suites="accepted",
        groups=("X25519", "prime256v1"),
        chain=(
            certificate("svc", ec.generate_private_key(ec.SECP256R1()), hashes.SHA256()),
            certificate("issuer", rsa.generate_private_key(65537, 3072), hashes.SHA384()),
            certificate("odd", ed25519.Ed25519PrivateKey.generate(), None),
        ),
    )
    silent = TlsService("eds:5432", (), "not offered", "refused", (), ())
    report = render_tls_report([service, silent], observed_at=NOW)

    assert report.startswith("# Relevé des paramètres TLS\n")
    assert "le 2026-12-10 à 09:30 UTC." in report
    assert "## `svc:8443`" in report
    assert (
        "- Négocié : TLS_AES_128_GCM_SHA256 en TLSv1.3 ; ECDHE-ECDSA-AES128-GCM-SHA256 en TLSv1.2"
    ) in report
    assert "- Offre de TLS 1.0 ou 1.1 : refusée\n" in report
    assert "- Offre de suites hors politique en TLS 1.2 : acceptée\n" in report
    assert "- Groupes d'échange de clés acceptés : X25519, prime256v1\n" in report
    assert (
        "  - `CN=svc` : clé sur la courbe secp256r1 (256 bits), signé avec sha256, "
        "valable jusqu'au 2026-12-17 09:30 UTC"
    ) in report
    assert "  - `CN=issuer` : clé RSA de 3072 bits, signé avec sha384," in report
    assert "  - `CN=odd` : clé Ed25519PublicKey, signé sans condensat séparé," in report
    assert "- Offre de TLS 1.0 ou 1.1 : non vérifiable depuis ce serveur\n" in report
    assert report.endswith("\n")
