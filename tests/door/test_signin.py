"""What a door takes from the identity provider, over TLS and signed, and what it refuses."""

from __future__ import annotations

import base64
import hashlib
import json
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from eds.door import signin
from eds.door.address import Opens
from eds.door.signin import (
    Keycloak,
    NoAnswerError,
    Question,
    Sessions,
    SignInError,
    TurnedAwayError,
)
from tests.door.certificates import Root

OPENS = Opens(client="a-door", profile="reidentification")
BACK = "https://door.example.org/retour"
HOME = "https://door.example.org/"
ASKED = Question("s" * 43, "n" * 43, "v" * 43, int(time.time()) + 600)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Realm:
    """An identity provider that answers one code, with what the test has it say."""

    def __init__(self, root: Root) -> None:
        self.claims: dict[str, Any] = {}
        self.signed: Callable[[dict[str, Any]], str] = lambda claims: jwt.encode(
            claims, KEY, "RS256", headers={"kid": "one"}
        )
        self.asked: dict[str, list[str]] = {}
        self.status = 200
        realm = self

        class Answers(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
                self._say({"keys": [public | {"kid": "one", "use": "sig", "alg": "RS256"}]})

            def do_POST(self) -> None:
                realm.asked = parse_qs(
                    self.rfile.read(int(self.headers["content-length"])).decode()
                )
                self._say({"id_token": realm.signed(realm.claims)}, realm.status)

            def _say(self, held: dict[str, Any], status: int = 200) -> None:
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(held).encode())

            def log_message(self, *_: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Answers)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(*root.sign("provider", "127.0.0.1"))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.issuer = f"https://127.0.0.1:{self.server.server_port}/realms/platform"
        now = int(time.time())
        self.claims = {
            "iss": self.issuer,
            "aud": OPENS.client,
            "iat": now,
            "exp": now + 60,
            "auth_time": now,
            "nonce": ASKED.nonce,
            "preferred_username": "camille.exemple",
            "groups": [OPENS.profile, "other"],
        }


@pytest.fixture
def root(tmp_path: Path) -> Root:
    return Root(tmp_path)


@pytest.fixture
def realm(root: Root) -> Iterator[Realm]:
    realm = Realm(root)
    thread = threading.Thread(target=realm.server.serve_forever, daemon=True)
    thread.start()
    yield realm
    realm.server.shutdown()
    realm.server.server_close()
    thread.join()


def test_a_code_is_exchanged_for_who_signed_in(realm: Realm, root: Root) -> None:
    provider = Keycloak(OPENS, realm.issuer, root.path, BACK, HOME)
    member, proof = provider.answer("the-code", ASKED)
    assert member == "camille.exemple"
    assert realm.asked == {
        "grant_type": ["authorization_code"],
        "client_id": [OPENS.client],
        "code": ["the-code"],
        "redirect_uri": [BACK],
        "code_verifier": [ASKED.verifier],
    }
    out = urlsplit(provider.leave(proof))
    assert parse_qs(out.query) == {"id_token_hint": [proof], "post_logout_redirect_uri": [HOME]}


def test_what_the_browser_carries_away_keeps_the_verifier_secret(root: Root) -> None:
    asked = Keycloak(OPENS, "https://identity.example.org/realms/x", root.path, BACK, HOME).ask(
        ASKED
    )
    query = parse_qs(urlsplit(asked).query)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(ASKED.verifier.encode()).digest())
    assert query["code_challenge"] == [challenge.decode().rstrip("=")]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [BACK]
    assert query["max_age"] == ["900"]
    assert ASKED.verifier not in asked


NOW = int(time.time())


@pytest.mark.parametrize(
    "changed",
    [
        {"iss": "https://elsewhere.example.org/realms/platform"},
        {"aud": "another-client"},
        {"aud": [OPENS.client, "x"], "iss": "x"},
        {"exp": NOW - 120},
        {"iat": NOW + 3600},
        {"nonce": "another"},
        {"nonce": None},
        {"auth_time": NOW - 3600},
        {"auth_time": None},
        {"preferred_username": None},
        {"preferred_username": ""},
        {"preferred_username": "two\nlines"},
        {"preferred_username": ["camille.exemple"]},
    ],
)
def test_a_token_that_says_anything_else_signs_nobody_in(
    realm: Realm, root: Root, changed: dict[str, Any]
) -> None:
    realm.claims = {
        name: value for name, value in (realm.claims | changed).items() if value is not None
    }
    with pytest.raises(SignInError) as refused:
        Keycloak(OPENS, realm.issuer, root.path, BACK, HOME).answer("the-code", ASKED)
    assert not isinstance(refused.value, TurnedAwayError)
    assert "elsewhere" not in str(refused.value)


def test_a_token_signed_another_way_signs_nobody_in(realm: Realm, root: Root) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for signed in (
        lambda claims: jwt.encode(claims, other, "RS256", headers={"kid": "one"}),
        lambda claims: jwt.encode(claims, KEY, "RS512", headers={"kid": "one"}),
        lambda claims: jwt.encode(claims, KEY, "RS256", headers={"kid": "unknown"}),
        lambda claims: jwt.encode(claims, "", "none", headers={"kid": "one"}),
        lambda claims: "not a token",
        lambda claims: None,
    ):
        realm.signed = signed  # type: ignore[assignment]
        with pytest.raises(SignInError, match="refused"):
            Keycloak(OPENS, realm.issuer, root.path, BACK, HOME).answer("the-code", ASKED)


@pytest.mark.parametrize("groups", [[], None, ["administration"], "reidentification-not"])
def test_someone_without_the_profile_is_named_and_turned_away(
    realm: Realm, root: Root, groups: object
) -> None:
    realm.claims["groups"] = groups
    with pytest.raises(TurnedAwayError) as turned:
        Keycloak(OPENS, realm.issuer, root.path, BACK, HOME).answer("the-code", ASKED)
    assert turned.value.member == "camille.exemple"


def test_a_provider_that_refuses_or_is_not_there_is_said_so(realm: Realm, root: Root) -> None:
    provider = Keycloak(OPENS, realm.issuer, root.path, BACK, HOME)
    realm.status = 400
    with pytest.raises(SignInError, match=r"refused the code \(400\)") as refused:
        provider.answer("the-code", ASKED)
    assert not isinstance(refused.value, NoAnswerError)
    realm.status = 502
    with pytest.raises(NoAnswerError, match=r"the provider fails \(502\)"):
        provider.answer("the-code", ASKED)
    absent = Keycloak(OPENS, "https://127.0.0.1:9/realms/platform", root.path, BACK, HOME)
    with pytest.raises(NoAnswerError, match="does not answer"):
        absent.answer("the-code", ASKED)


def test_a_provider_under_another_root_is_not_believed(realm: Realm, tmp_path: Path) -> None:
    (tmp_path / "other").mkdir()
    provider = Keycloak(OPENS, realm.issuer, Root(tmp_path / "other").path, BACK, HOME)
    with pytest.raises(SignInError, match="does not answer"):
        provider.answer("the-code", ASKED)
    assert realm.asked == {}


def test_what_a_browser_brings_back_is_read_strictly() -> None:
    kept = ASKED.kept()
    assert Question.read(kept) == ASKED
    for other in ("", kept[1:], f"{kept}x", f"{kept}\n", kept.replace(".", ";"), f"{kept}0000"):
        assert Question.read(other) is None, other


class Believes:
    def ask(self, question: Question) -> str:
        return question.state

    def answer(self, code: str, question: Question) -> tuple[str, str]:
        return code, "proof"

    def leave(self, proof: str) -> str:
        return proof


def test_the_oldest_session_goes_when_there_are_too_many(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signin, "HELD_AT_ONCE", 2)
    now = datetime.now(UTC)
    sessions = Sessions(Believes(), lambda: now)
    names = []
    for member in ("a", "b", "c"):
        kept, state = sessions.begin()
        names.append(sessions.finish(kept, state, member)[0])
    assert [sessions.find(name) is not None for name in names] == [False, True, True]
    now += timedelta(days=1)
    assert sessions.find(names[2]) is None
