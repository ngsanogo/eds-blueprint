"""The lab's administrator, played by a script: signs in, and has their SSH key signed.

A person runs `step ssh certificate` and signs in in their browser. This does
what the browser and the person would: it opens the provider's sign-in page,
gives the password and a code from the authenticator, and, the first time,
changes the temporary password and adds the authenticator the provider asks
for. It then shows the token the provider gave to the platform's authority,
which signs the administrator's SSH key.

What the administrator holds is kept beside their key: the password and the
authenticator's seed, in a file only its owner reads.

    uv run python -m tests.deployment.administrator --name lab-admin --people .lab/people \\
        --root .lab/pki/root_ca.crt --via svc:443=127.0.0.1:2443 --via svc:8443=127.0.0.1:2843
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import os
import re
import secrets
import socket
import sys
import time
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from eds.administration.administrators import CLIENT
from eds.identity import policy
from eds.identity.accounts import temporary_password
from eds.identity.realm import REALM
from tests.deployment.observe import FIELD, FORM, Answer, Caller, code_at, trusting

PROVIDER = "https://svc"
AUTHORITY = "https://svc:8443"
# Where the person's own command waits for the browser to come back.
BACK = "http://127.0.0.1:47213/"
CODE: dict[str, Any] = {
    "digits": policy.CODE_DIGITS,
    "seconds": policy.CODE_SECONDS,
    "digest": policy.CODE_DIGEST,
}
PAGES = 8
SECRET = re.compile(r'<input[^>]*\bname="totpSecret"[^>]*\bvalue="([^"]+)"')
SAID = re.compile(
    r'<span[^>]*kc-feedback-text[^>]*>\s*([^<]+?)\s*</span>|class="[^"]*alert[^"]*"[^>]*>\s*([^<]+?)\s*<'
)


class SignInError(Exception):
    """The administrator could not get a certificate; the message says why."""


def reroute(routes: dict[tuple[str, int], tuple[str, int]]) -> None:
    """Connect to the lab's published ports while still naming the hosts the certificates name."""
    connect = socket.create_connection

    def rerouted(address: tuple[str, int], *args: Any, **kwargs: Any) -> socket.socket:
        return connect(routes.get(address, address), *args, **kwargs)

    socket.create_connection = rerouted  # type: ignore[assignment]


class Held:
    """What the administrator holds: their password and their authenticator's seed."""

    def __init__(self, people: Path, name: str) -> None:
        self.file = people / f"{name}.json"
        self.temporary = people / f"{name}.password"
        self.state: dict[str, Any] = {}
        if self.file.is_file():
            self.state = json.loads(self.file.read_text(encoding="utf-8"))
        elif self.temporary.is_file():
            self.state = {"password": self.temporary.read_text(encoding="utf-8").strip()}
        else:
            raise SignInError(f"nothing in {people} says how {name} signs in")

    def keep(self, **changed: Any) -> None:
        self.state |= changed
        with os.fdopen(
            os.open(self.file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w"
        ) as out:
            json.dump(self.state, out)
        self.temporary.unlink(missing_ok=True)

    def code(self) -> str:
        """A code the provider has not taken yet: a period's code is taken once."""
        seconds = policy.CODE_SECONDS
        now = int(time.time() // seconds)
        counter = max(now, int(self.state.get("counter", 0)) + 1)
        if counter > now + 1:  # the next period's code is accepted a period early, no later
            time.sleep((counter - 1) * seconds - time.time() + 0.5)
        self.keep(counter=counter)
        return code_at(self.state["seed"], CODE, counter * seconds)


def follow(caller: Caller, page: Answer) -> Answer:
    for _ in range(PAGES):
        if not page.location.startswith(PROVIDER):
            return page
        page = caller.send("GET", page.location)
    return page


def sign_in(caller: Caller, name: str, held: Held) -> str:
    """The token the provider gives the administrator's command, once they signed in."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    realm = f"{PROVIDER}/realms/{REALM}/protocol/openid-connect"
    asking = f"{realm}/auth?" + urllib.parse.urlencode(
        {
            "client_id": CLIENT,
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": BACK,
            "state": secrets.token_urlsafe(16),
            "nonce": secrets.token_urlsafe(16),
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
    )
    page = follow(caller, caller.send("GET", asking))
    for _ in range(PAGES):
        if page.location.startswith(BACK):
            break
        fields, form = set(FIELD.findall(page.body)), FORM.search(page.body)
        if form is None:
            raise SignInError(f"the provider showed no form ({page.status}): {said(page)}")
        if "username" in fields:
            answer = {"username": name, "password": held.state["password"]}
        elif "password-new" in fields:
            new = temporary_password()
            answer = {"password-new": new, "password-confirm": new}
        elif "totpSecret" in fields:
            seed = html.unescape(SECRET.search(page.body)[1])  # type: ignore[index]
            held.keep(seed=seed)
            answer = {"totpSecret": seed, "totp": held.code(), "userLabel": "lab"}
        elif "otp" in fields:
            answer = {"otp": held.code()}
        else:
            raise SignInError(f"the provider asks for {sorted(fields)}: {said(page)}")
        page = follow(caller, caller.send("POST", html.unescape(form[1]), form=answer))
        if "password-new" in answer and "password-new" not in FIELD.findall(page.body):
            held.keep(password=answer["password-new"])
    else:
        raise SignInError("the provider kept asking")
    granted = urllib.parse.parse_qs(urllib.parse.urlsplit(page.location).query).get("code")
    if not granted:
        raise SignInError(f"the provider sent the browser back without a code: {page.location}")
    token = caller.send(
        "POST",
        f"{realm}/token",
        form={
            "grant_type": "authorization_code",
            "client_id": CLIENT,
            "code": granted[0],
            "redirect_uri": BACK,
            "code_verifier": verifier,
        },
    ).json()
    if not isinstance(token, dict) or "id_token" not in token:
        raise SignInError(f"the provider gave no token: {token}")
    return str(token["id_token"])


def said(page: Answer) -> str:
    found = SAID.search(page.body)
    return html.unescape(next(text for text in found.groups() if text)) if found else "nothing"


def certify(caller: Caller, name: str, key: Path, token: str) -> Path:
    """Has the authority sign the key; the certificate is written beside it."""
    kind, encoded, *_ = key.with_name(f"{key.name}.pub").read_text(encoding="ascii").split()
    answer = caller.send(
        "POST",
        f"{AUTHORITY}/1.0/ssh/sign",
        body={"publicKey": encoded, "ott": token, "certType": "user", "principals": [name]},
    )
    signed = answer.json()
    if answer.status != 201 or not isinstance(signed, dict) or "crt" not in signed:
        raise SignInError(f"the authority refused ({answer.status}): {answer.body.strip()}")
    written = key.with_name(f"{key.name}-cert.pub")
    written.write_text(f"{kind}-cert-v01@openssh.com {signed['crt']} {name}\n", encoding="ascii")
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True)
    parser.add_argument("--people", type=Path, required=True, help="where the person's files are")
    parser.add_argument("--root", type=Path, required=True, help="the site's root certificate")
    parser.add_argument(
        "--via", action="append", default=[], help="host:port=address:port the lab publishes"
    )
    arguments = parser.parse_args(argv)
    routes = {}
    for route in arguments.via:
        named, _, published = route.partition("=")
        host, _, port = named.rpartition(":")
        address, _, published_port = published.rpartition(":")
        routes[(host, int(port))] = (address, int(published_port))
    reroute(routes)
    try:
        held = Held(arguments.people, arguments.name)
        caller = Caller(trusting(str(arguments.root)))
        token = sign_in(caller, arguments.name, held)
        written = certify(caller, arguments.name, arguments.people / arguments.name, token)
    except SignInError as error:
        print(f"{arguments.name}: {error}", file=sys.stderr)
        return 1
    print(f"{arguments.name}: signed in; certificate written to {written}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
