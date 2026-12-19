"""Signing in at the identity provider, and what a session here lasts.

People sign in there, with a password and a second factor; this service sees
neither. It sends the browser away with a question of its own, and takes back
a code that it alone can exchange (PKCE) for a token that says who signed in
and which profiles they hold. Whoever lacks the profile the door opens to gets
no session.

Sessions are kept in memory: none outlives the service, and none lasts longer
than an hour, after which the provider is asked again. Someone whose profile
was withdrawn is out within that.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any, Protocol

import jwt

from eds.door.address import Opens

# How the provider signs its tokens: another way is refused, whatever a token says.
SIGNED_WITH = ("RS256",)
REQUIRED = ("exp", "iat", "aud", "iss", "nonce", "auth_time", "preferred_username")
CLOCKS_APART = timedelta(seconds=30)

SIGN_IN_WITHIN = timedelta(minutes=10)
# How long ago a person may have typed their password and second factor for
# the provider to let them in here without asking again.
TYPED_WITHIN = timedelta(minutes=15)
SESSION_LASTS = timedelta(hours=1)
SESSION_SLEEPS = timedelta(minutes=15)
# Sessions held at once: more than a hospital will ever need.
HELD_AT_ONCE = 1_000
PROVIDER_SECONDS = 10
# A token answer is a few kilobytes.
LONGEST_ANSWER = 256 * 1024


# What a browser brings back of its question: three values drawn here, and a time.
KEPT = re.compile(r"([\w-]{43})\.([\w-]{43})\.([\w-]{43})\.([0-9]{1,12})", re.ASCII)
# A member as the register of requests takes one (`correspondence.member`).
MEMBER = re.compile(r"[^\s\x00-\x1f\x7f-\x9f]{1,255}")


class SignInError(Exception):
    """Nobody is signed in; the message says why, for the journal, and holds no token."""


class NoAnswerError(SignInError):
    """The provider is not there, or fails: that says nothing of whoever was signing in."""


class TurnedAwayError(SignInError):
    """Someone signed in who does not hold the profile."""

    def __init__(self, member: str, profile: str, proof: str) -> None:
        super().__init__(f"`{member}` does not hold the profile `{profile}`")
        self.member = member
        # The provider's session is still theirs: closing it lets another account in.
        self.proof = proof


@dataclass(frozen=True)
class Question:
    """What was asked of the provider for one browser, and what its answer must match."""

    state: str
    nonce: str
    verifier: str
    until: int  # in seconds of the clock's epoch

    def kept(self) -> str:
        """What the browser keeps of it, in a cookie that no page reads and no other site sets.

        Nothing is held here meanwhile, so that strangers who knock cannot
        push out someone who is typing their password.
        """
        return f"{self.state}.{self.nonce}.{self.verifier}.{self.until}"

    @classmethod
    def read(cls, kept: str) -> Question | None:
        found = KEPT.fullmatch(kept)
        return cls(found[1], found[2], found[3], int(found[4])) if found else None


@dataclass
class Session:
    member: str
    # What a form of ours carries, and another site's cannot.
    token: str
    # Given back to the provider to close its own session.
    proof: str
    until: datetime
    sleeps_at: datetime


class Provider(Protocol):
    def ask(self, question: Question) -> str: ...

    def answer(self, code: str, question: Question) -> tuple[str, str]: ...

    def leave(self, proof: str) -> str: ...


def _drawn() -> str:
    return secrets.token_urlsafe(32)


class Keycloak:
    """The platform's identity provider, spoken to over TLS with the site's root alone."""

    def __init__(self, opens: Opens, issuer: str, root: Path, back: str, home: str) -> None:
        self.opens = opens
        self.issuer = issuer
        self.back = back
        self.home = home
        self._at = f"{issuer}/protocol/openid-connect"
        self._trusted = ssl.create_default_context(cafile=str(root))
        self._trusted.minimum_version = ssl.TLSVersion.TLSv1_2
        self._keys = jwt.PyJWKClient(
            f"{self._at}/certs", timeout=PROVIDER_SECONDS, ssl_context=self._trusted
        )

    def ask(self, question: Question) -> str:
        """Where to send the browser."""
        challenge = hashlib.sha256(question.verifier.encode()).digest()
        return f"{self._at}/auth?" + urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": self.opens.client,
                "redirect_uri": self.back,
                "scope": "openid",
                "state": question.state,
                "nonce": question.nonce,
                "max_age": int(TYPED_WITHIN.total_seconds()),
                "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )

    def answer(self, code: str, question: Question) -> tuple[str, str]:
        """Who signed in, holding the profile, and the provider's token that says so."""
        asked = urllib.request.Request(  # noqa: S310 - the settings take `https://` alone
            f"{self._at}/token",
            data=urllib.parse.urlencode(
                {
                    "grant_type": "authorization_code",
                    "client_id": self.opens.client,
                    "code": code,
                    "redirect_uri": self.back,
                    "code_verifier": question.verifier,
                }
            ).encode(),
        )
        try:
            with urllib.request.urlopen(  # noqa: S310 - idem
                asked, timeout=PROVIDER_SECONDS, context=self._trusted
            ) as answered:
                proof = json.loads(answered.read(LONGEST_ANSWER))["id_token"]
            key = self._keys.get_signing_key_from_jwt(proof)
            said: dict[str, Any] = jwt.decode(
                proof,
                key,
                algorithms=list(SIGNED_WITH),
                audience=self.opens.client,
                issuer=self.issuer,
                leeway=CLOCKS_APART,
                options={"require": [*REQUIRED]},
            )
        except urllib.error.HTTPError as error:
            if error.code >= HTTPStatus.INTERNAL_SERVER_ERROR:
                raise NoAnswerError(f"the provider fails ({error.code})") from None
            raise SignInError(f"the provider refused the code ({error.code})") from None
        except (OSError, jwt.PyJWKClientConnectionError) as error:
            why = type(getattr(error, "reason", None) or error).__name__
            raise NoAnswerError(f"the provider does not answer: {why}") from None
        except (jwt.PyJWTError, ValueError, KeyError, TypeError) as error:
            raise SignInError(f"the provider's token is refused: {type(error).__name__}") from None
        if not secrets.compare_digest(str(said["nonce"]), question.nonce):
            raise SignInError("the provider's token answers another question")
        # Typed before this sign-in began, if at all: the question waits ten minutes at most.
        typed = said["auth_time"]
        since = question.until - (SIGN_IN_WITHIN + TYPED_WITHIN + CLOCKS_APART).total_seconds()
        if not isinstance(typed, int) or typed < since:
            raise SignInError("the second factor was typed too long ago")
        member = said["preferred_username"]
        if not isinstance(member, str) or not MEMBER.fullmatch(member):
            raise SignInError("the provider's token names nobody")
        groups = said.get("groups")
        if not isinstance(groups, list) or self.opens.profile not in groups:
            raise TurnedAwayError(member, self.opens.profile, proof)
        return member, proof

    def leave(self, proof: str) -> str:
        """Where to send the browser to close the provider's session too."""
        return f"{self._at}/logout?" + urllib.parse.urlencode(
            {"id_token_hint": proof, "post_logout_redirect_uri": self.home}
        )


class Sessions:
    """Who is in. The oldest session goes when there are too many."""

    def __init__(self, provider: Provider, clock: Callable[[], datetime]) -> None:
        self.provider = provider
        self.clock = clock
        self._open: OrderedDict[str, Session] = OrderedDict()
        self._lock = threading.Lock()

    def begin(self) -> tuple[str, str]:
        """What the browser keeps to come back with, and where it goes meanwhile."""
        until = int((self.clock() + SIGN_IN_WITHIN).timestamp())
        question = Question(_drawn(), _drawn(), _drawn(), until)
        return question.kept(), self.provider.ask(question)

    def finish(self, kept: str, state: str, code: str) -> tuple[str, Session]:
        """Opens a session for who the provider says signed in, from the browser that asked."""
        question = Question.read(kept)
        if question is None or self.clock().timestamp() >= question.until:
            raise SignInError("no sign-in is under way for this browser")
        if not secrets.compare_digest(state.encode(), question.state.encode()):
            raise SignInError("the browser brings back another question's answer")
        if not code:
            raise SignInError("the provider gave no code")
        member, proof = self.provider.answer(code, question)
        now = self.clock()
        session = Session(member, _drawn(), proof, now + SESSION_LASTS, now + SESSION_SLEEPS)
        name = _drawn()
        with self._lock:
            while len(self._open) >= HELD_AT_ONCE:
                self._open.popitem(last=False)
            self._open[name] = session
        return name, session

    def find(self, name: str) -> Session | None:
        now = self.clock()
        with self._lock:
            session = self._open.get(name)
            if session is None:
                return None
            if now >= min(session.until, session.sleeps_at):
                del self._open[name]
                return None
            session.sleeps_at = now + SESSION_SLEEPS
            return session

    def close(self, name: str) -> None:
        with self._lock:
            self._open.pop(name, None)
