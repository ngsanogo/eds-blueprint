from __future__ import annotations

import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.asymmetric.types import CertificateIssuerPrivateKeyTypes
from cryptography.x509.oid import NameOID

from eds.network.matrix import Channel, platform_matrix
from eds.pki.policy import (
    OUTSIDE_TLS12,
    TLS12_SUITES,
    certificate_problems,
    suite_conforms,
)
from tests.deployment.test_encryption import (
    ASKED_ON_RENEWAL,
    FOR_PEOPLE,
    MUTUALLY_AUTHENTICATED,
    STARTED_BY_PEOPLE,
    TO_THE_ESTABLISHMENT,
)

ROLE = Path(__file__).parents[2] / "deploy" / "roles" / "pki"
NOW = datetime(2026, 12, 10, tzinfo=UTC)


def self_signed(
    key: CertificateIssuerPrivateKeyTypes, digest: hashes.HashAlgorithm | None
) -> x509.Certificate:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "host.example")])
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(NOW)
        .not_valid_after(NOW + timedelta(days=1))
        .sign(key, digest)  # type: ignore[arg-type]
    )


def test_only_modern_suites_conform() -> None:
    assert suite_conforms("TLSv1.3", "TLS_AES_128_GCM_SHA256")
    assert suite_conforms("TLSv1.3", "TLS_CHACHA20_POLY1305_SHA256")
    assert not suite_conforms("TLSv1.3", "TLS_AES_128_CCM_8_SHA256")
    assert suite_conforms("TLSv1.2", "ECDHE-ECDSA-AES128-GCM-SHA256")
    assert not suite_conforms("TLSv1.2", "ECDHE-RSA-AES256-SHA384")
    assert not suite_conforms("TLSv1.2", "AES128-GCM-SHA256")
    assert not suite_conforms("TLSv1.2", "DHE-RSA-AES128-GCM-SHA256")
    assert not suite_conforms("TLSv1.1", "ECDHE-ECDSA-AES128-GCM-SHA256")
    assert not suite_conforms("TLSv1.2", "TLS_AES_128_GCM_SHA256")


def test_the_offer_of_refused_suites_holds_none_the_policy_accepts() -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.set_ciphers(OUTSIDE_TLS12)
    offered = {
        cipher["name"] for cipher in context.get_ciphers() if cipher["protocol"] != "TLSv1.3"
    }
    assert not offered & set(TLS12_SUITES.values())
    # Without forward secrecy, in CBC mode, with a finite-field exchange: all are offered.
    assert {"AES128-GCM-SHA256", "ECDHE-RSA-AES128-SHA256", "DHE-RSA-AES128-GCM-SHA256"} <= offered


@pytest.mark.parametrize(
    ("key", "digest", "problems"),
    [
        (ec.generate_private_key(ec.SECP256R1()), hashes.SHA256(), []),
        (ec.generate_private_key(ec.SECP384R1()), hashes.SHA384(), []),
        (rsa.generate_private_key(65537, 3072), hashes.SHA256(), []),
        (
            ec.generate_private_key(ec.SECP256K1()),
            hashes.SHA256(),
            ["its key is on the curve secp256k1"],
        ),
        (
            rsa.generate_private_key(65537, 2048),
            hashes.SHA256(),
            ["its RSA key has 2048 bits, fewer than 3072"],
        ),
        (
            ed25519.Ed25519PrivateKey.generate(),
            None,
            [
                "its key is of a kind the rules do not list (Ed25519PublicKey)",
                "it is signed with no separate digest",
            ],
        ),
        (
            ec.generate_private_key(ec.SECP256R1()),
            hashes.SHA224(),
            ["it is signed with sha224"],
        ),
    ],
)
def test_a_certificate_is_judged_on_its_key_and_signature(
    key: CertificateIssuerPrivateKeyTypes,
    digest: hashes.HashAlgorithm | None,
    problems: list[str],
) -> None:
    assert certificate_problems(self_signed(key, digest)) == problems


def test_the_authority_is_deployed_within_the_policy_and_the_matrix() -> None:
    defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text(encoding="utf-8"))
    assert set(defaults["pki_tls12_suites"]) <= set(TLS12_SUITES)
    flows = {flow.id: flow for flow in platform_matrix().flows}
    assert defaults["pki_port"] == flows["certificate-authority"].port
    # The deployment proof holds a certificate to be renewed before half its life.
    assert defaults["pki_renew_after_percent"] <= 33


def test_every_tls_flow_says_who_authenticates_its_caller() -> None:
    over_tls = {flow.id for flow in platform_matrix().flows if flow.channel is Channel.TLS}
    sets = (MUTUALLY_AUTHENTICATED, STARTED_BY_PEOPLE, TO_THE_ESTABLISHMENT, FOR_PEOPLE)
    assert over_tls == frozenset().union(*sets)
    # Each flow is in one of them, and one alone.
    assert len(over_tls) == sum(map(len, sets))
    assert ASKED_ON_RENEWAL <= MUTUALLY_AUTHENTICATED
