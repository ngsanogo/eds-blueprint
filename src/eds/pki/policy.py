"""What the platform accepts of a TLS endpoint, and of the keys behind it.

This policy is the project's reading of three texts, and no authority has
reviewed it:

- annex B1 of the RGS v2.0, "Règles et recommandations concernant le choix et
  le dimensionnement des mécanismes cryptographiques", version 2.03 of
  21 February 2014;
- ANSSI's guide of the same title, which carries those rules on
  (ANSSI-PG-083: version 2.04 of 1 January 2020, version 3.00 of 20 March 2026);
- ANSSI's "Recommandations de sécurité relatives à TLS", version 1.2 of
  26 March 2020, from which the suites and groups are taken.

Where a rule and a recommendation differ, the stricter one is kept when it
costs nothing: RSA keys of 3072 bits, no finite-field key exchange, no CCM.

Two choices rest on the TLS guide alone, as the project reads it, and the
guide to mechanisms does not name them:

- a key exchange on Curve25519 (and Curve448). Curve25519 works in a group of
  253 bits: above the 250 bits version 3.00 asks of an elliptic curve
  (§2.2.1.2, whose examples are FRP256v1, the NIST P curves and the brainpool
  curves), and below what the project read in the 2014 text;
- ChaCha20-Poly1305. Version 3.00 names ChaCha20 as a stream cipher to be
  completed by an integrity mechanism, and does not name Poly1305.

A site held to one version of these texts checks the policy against that
version; the registry's answers carry the same reserve (SEC-RES-3).
"""

from __future__ import annotations

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa

PROTOCOLS = frozenset({"TLSv1.2", "TLSv1.3"})

TLS13_SUITES = frozenset(
    {
        "TLS_AES_256_GCM_SHA384",
        "TLS_AES_128_GCM_SHA256",
        "TLS_CHACHA20_POLY1305_SHA256",
    }
)

# TLS 1.2: forward secrecy on an elliptic curve, authenticated encryption. Each
# suite under the name the standard gives it and under the one OpenSSL reports.
TLS12_SUITES = {
    "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384": "ECDHE-ECDSA-AES256-GCM-SHA384",
    "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256": "ECDHE-ECDSA-AES128-GCM-SHA256",
    "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384": "ECDHE-RSA-AES256-GCM-SHA384",
    "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256": "ECDHE-RSA-AES128-GCM-SHA256",
    "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256": "ECDHE-ECDSA-CHACHA20-POLY1305",
    "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256": "ECDHE-RSA-CHACHA20-POLY1305",
}

# An OpenSSL offer of every TLS 1.2 suite the policy refuses, old ones included.
OUTSIDE_TLS12 = "ALL:COMPLEMENTOFALL:!ECDHE+AESGCM:!ECDHE+CHACHA20:@SECLEVEL=0"

# Key-exchange groups, under OpenSSL's names.
GROUPS = frozenset({"prime256v1", "secp384r1", "secp521r1", "X25519", "X448"})
# A group below the rule, to check that an endpoint refuses it.
WEAK_GROUP = "secp224r1"

CURVES = (
    ec.SECP256R1,
    ec.SECP384R1,
    ec.SECP521R1,
    ec.BrainpoolP256R1,
    ec.BrainpoolP384R1,
    ec.BrainpoolP512R1,
)
# As the project reads the rule, 2048 bits are allowed until 2030; an authority's
# certificate outlives that date.
RSA_BITS = 3072
DIGESTS = (hashes.SHA256, hashes.SHA384, hashes.SHA512)


def suite_conforms(protocol: str, suite: str) -> bool:
    """Whether a negotiated suite, as OpenSSL names it, is one the policy accepts."""
    if protocol == "TLSv1.3":
        return suite in TLS13_SUITES
    return protocol == "TLSv1.2" and suite in TLS12_SUITES.values()


def key_problems(key: object) -> list[str]:
    """What the policy refuses in a public key; empty when nothing."""
    if isinstance(key, ec.EllipticCurvePublicKey):
        if not isinstance(key.curve, CURVES):
            return [f"its key is on the curve {key.curve.name}"]
    elif isinstance(key, rsa.RSAPublicKey):
        if key.key_size < RSA_BITS:
            return [f"its RSA key has {key.key_size} bits, fewer than {RSA_BITS}"]
    else:
        return [f"its key is of a kind the rules do not list ({type(key).__name__})"]
    return []


def certificate_problems(certificate: x509.Certificate) -> list[str]:
    """What the policy refuses in a certificate's key and signature; empty when nothing."""
    problems = key_problems(certificate.public_key())
    digest = certificate.signature_hash_algorithm
    if not isinstance(digest, DIGESTS):
        name = digest.name if digest is not None else "no separate digest"
        problems.append(f"it is signed with {name}")
    return problems
