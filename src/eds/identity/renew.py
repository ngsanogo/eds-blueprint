#!/usr/bin/env python3
"""Forces a password change on administration accounts whose password is too old.

Runs on the host that holds the identity provider, with the standard library
and `step` (already installed for the host's certificates). It signs a request
as deployment does, lists every person in a privileged group, and adds the
UPDATE_PASSWORD action when their password is older than the schedule.
Without `--apply` it only prints who would be asked to renew.

Its settings are always read from `SETTINGS`, which the deployment writes:
URL, realm, client, key, CA, groups and days. None of those is taken from the
command line — a path or URL another account could supply would reach `step`
or the provider.

A person of the establishment's directory is left alone: their password is
the directory's, which the provider can neither change nor age (ADR 17).
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

UPDATE_PASSWORD = "UPDATE_PASSWORD"  # noqa: S105 - Keycloak's required-action id
DAY_MS = 24 * 60 * 60 * 1000
# Where the deployment writes who to renew, and with which key.
SETTINGS = Path("/etc/eds-blueprint/identity/renew.json")


class RenewError(RuntimeError):
    """The provider could not be reached, or refused the request."""


@dataclass(frozen=True)
class Settings:
    url: str
    realm: str
    client: str
    key: Path
    ca: Path
    groups: tuple[str, ...]
    days: int

    @classmethod
    def read(cls, file: Path) -> Settings:
        """The settings in `file`, which only the account running the tool may write.

        They name a key and a URL the tool uses as root on a host: a file
        someone else could write would let them point the tool anywhere.
        """
        try:
            written_by_another(file)
            data = json.loads(file.read_text(encoding="utf-8"))
            settings = cls(
                url=str(data["url"]).rstrip("/"),
                realm=str(data["realm"]),
                client=str(data["client"]),
                key=Path(data["key"]),
                ca=Path(data["ca"]),
                groups=tuple(str(group) for group in data["groups"]),
                days=int(data["days"]),
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise RenewError(f"cannot read the settings in {file}: {error!r}") from error
        parsed = urlparse(settings.url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise RenewError(f"{file}: `url` must be an https URL without credentials")
        if not settings.key.is_absolute() or not settings.ca.is_absolute():
            raise RenewError(f"{file}: the key and CA paths are absolute")
        if " " in str(settings.key) or " " in str(settings.ca):
            raise RenewError(f"{file}: the key and CA paths may not hold a space")
        if settings.days < 1:
            raise RenewError(f"{file}: days must be at least 1")
        if not settings.groups:
            raise RenewError(f"{file}: no group whose members renew")
        if not settings.realm or not settings.client:
            raise RenewError(f"{file}: realm and client are required")
        return settings


def written_by_another(path: Path) -> None:
    """Refuses a file that an account but this one may write."""
    held = path.stat()
    if held.st_uid != os.geteuid() or held.st_mode & 0o022:
        raise RenewError(f"{path} may be written by another account than the one running this tool")


def sign_assertion(key: Path, client: str, audience: str) -> str:
    claims = [f"--iss={client}", f"--sub={client}", f"--aud={audience}"]
    once = [f"--exp={int(time.time()) + 60}", f"--jti={uuid.uuid4().hex}"]
    done = subprocess.run(  # noqa: S603 - fixed tool on this host's PATH
        ["step", "crypto", "jwt", "sign", f"--key={key}", *claims, *once],  # noqa: S607
        input="{}",
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise RenewError(done.stderr.strip() or "step could not sign the request")
    return done.stdout.strip()


def ask(
    method: str,
    url: str,
    *,
    token: str | None = None,
    form: dict[str, str] | None = None,
    body: Any = None,
    ca: Path | None = None,
) -> tuple[int, Any]:
    data: bytes | None = None
    headers: dict[str, str] = {}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(  # noqa: S310 - the provider's own URL, over TLS
        url, data=data, headers=headers, method=method
    )
    context = ssl.create_default_context(cafile=ca) if ca is not None else None
    try:
        with urllib.request.urlopen(request, context=context, timeout=60) as answer:  # noqa: S310
            raw = answer.read()
            return answer.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw.decode("utf-8", errors="replace") if raw else None
        return error.code, payload


def token_for(url: str, client: str, key: Path, ca: Path) -> str:
    assertion = sign_assertion(key, client, f"{url}/realms/master")
    status, granted = ask(
        "POST",
        f"{url}/realms/master/protocol/openid-connect/token",
        form={
            "grant_type": "client_credentials",
            "client_id": client,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": assertion,
        },
        ca=ca,
    )
    if status != 200 or not isinstance(granted, dict) or "access_token" not in granted:
        raise RenewError(f"the provider refused a token ({status})")
    return str(granted["access_token"])


def password_age_days(credentials: list[dict[str, Any]], now_ms: int) -> int | None:
    """Age in whole days of the person's password credential, if they have one."""
    passwords = [item for item in credentials if item.get("type") == "password"]
    if not passwords:
        return None
    created = max(int(item.get("createdDate") or 0) for item in passwords)
    if created <= 0:
        return None
    return max(0, (now_ms - created) // DAY_MS)


def due(
    members: list[dict[str, Any]],
    credentials_of: dict[str, list[dict[str, Any]]],
    *,
    days: int,
    now_ms: int,
) -> list[dict[str, Any]]:
    """People whose password the provider holds and is at least `days` old."""
    found = []
    for person in members:
        if person.get("federationLink"):
            continue
        age = password_age_days(credentials_of.get(person["id"], []), now_ms)
        if age is not None and age >= days:
            found.append({**person, "password_age_days": age})
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--apply",
        action="store_true",
        help="add UPDATE_PASSWORD; without it, only print who would renew",
    )
    arguments = parser.parse_args(argv)

    try:
        settings = Settings.read(SETTINGS)
        token = token_for(settings.url, settings.client, settings.key, settings.ca)
    except RenewError as error:
        print(error, file=sys.stderr)
        return 2

    admin = f"{settings.url}/admin/realms/{settings.realm}"
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    members: dict[str, dict[str, Any]] = {}
    for name in settings.groups:
        status, groups = ask(
            "GET", f"{admin}/groups?search={name}&exact=true&max=100", token=token, ca=settings.ca
        )
        if status != 200 or not isinstance(groups, list):
            print(f"could not list group `{name}` ({status})", file=sys.stderr)
            return 2
        group = next((item for item in groups if item.get("name") == name), None)
        if group is None:
            print(f"no group `{name}`", file=sys.stderr)
            return 2
        status, people = ask(
            "GET", f"{admin}/groups/{group['id']}/members?max=1000", token=token, ca=settings.ca
        )
        if status != 200 or not isinstance(people, list):
            print(f"could not list members of `{name}` ({status})", file=sys.stderr)
            return 2
        for person in people:
            members[person["id"]] = {
                "id": person["id"],
                "username": person.get("username"),
                "requiredActions": list(person.get("requiredActions") or []),
                "federationLink": person.get("federationLink"),
            }

    credentials_of: dict[str, list[dict[str, Any]]] = {}
    for person_id in members:
        status, credentials = ask(
            "GET", f"{admin}/users/{person_id}/credentials", token=token, ca=settings.ca
        )
        credentials_of[person_id] = (
            credentials if status == 200 and isinstance(credentials, list) else []
        )

    renewing = due(list(members.values()), credentials_of, days=settings.days, now_ms=now_ms)
    for person in renewing:
        if arguments.apply and UPDATE_PASSWORD not in person["requiredActions"]:
            status, held = ask("GET", f"{admin}/users/{person['id']}", token=token, ca=settings.ca)
            if status != 200 or not isinstance(held, dict):
                print(f"could not read `{person['username']}` ({status})", file=sys.stderr)
                return 2
            held["requiredActions"] = list(
                dict.fromkeys([*(held.get("requiredActions") or []), UPDATE_PASSWORD])
            )
            status, _ = ask(
                "PUT", f"{admin}/users/{person['id']}", token=token, body=held, ca=settings.ca
            )
            if status not in {204, 200}:
                print(f"could not renew `{person['username']}` ({status})", file=sys.stderr)
                return 2
        # An account's name and how old its password is, in days: never the password.
        print(f"{person['username']}\t{person['password_age_days']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
