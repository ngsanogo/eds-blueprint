"""Who may deposit, and how they are let in.

A source is a system the site's catalogue declares. It has an account of its
own on the host of the intake zone, at a door that is not the
administrators': that door transfers files and nothing else, confines each
account to its own folder, and is reached from the sources' addresses alone.
A key opens it, whose public half the site hands over in a file that bears
the source's name.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.serialization import load_ssh_public_key

from eds.intake.sources import Catalogue
from eds.intake.transit import ACCOUNT, INCOMING, REPORTS
from eds.network.matrix import platform_matrix
from eds.pki.policy import key_problems

# The flow of the matrix that ends at this door.
FLOW = "deposits"
# The group of the sources' accounts, which alone that door lets in.
GROUP = "eds-blueprint-sources"
# What Debian accepts of an account's name.
LONGEST_ACCOUNT = 32
# One key a line, as OpenSSH writes a public key: no option may come before it.
KEY = re.compile(r"(ssh-ed25519|ecdsa-sha2-nistp\d+|ssh-rsa) ([A-Za-z0-9+/]+={0,2})(?: .*)?")


class DoorsError(Exception):
    """The sources cannot be let in as the site declares them; `problems` says why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def _keys(path: Path) -> tuple[list[str], list[str]]:
    """The keys a file holds, without their comments, and what is wrong with it."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        return [], [f"{path}: cannot be read: {error.strerror}"]
    except UnicodeDecodeError:
        return [], [f"{path}: is not a public key"]
    keys, problems = [], []
    for number, line in enumerate(lines, start=1):
        if not line.strip() or line.startswith("#"):
            continue
        written = KEY.fullmatch(line.strip())
        if written is None:
            problems.append(f"{path}, line {number}: is not an OpenSSH public key, and no more")
            continue
        key = f"{written[1]} {written[2]}"
        try:
            read = load_ssh_public_key(key.encode("ascii"))
        except (ValueError, UnsupportedAlgorithm):
            problems.append(f"{path}, line {number}: is not a key that can be read")
            continue
        # OpenSSH signs with Ed25519 as the administrators' certificates do (ADR 15).
        if not isinstance(read, ed25519.Ed25519PublicKey):
            problems += [f"{path}, line {number}: {problem}" for problem in key_problems(read)]
        keys.append(key)
    if not keys and not problems:
        problems.append(f"{path}: holds no key")
    return keys, problems


def doors(catalogue: Catalogue | None, handed: Path | None) -> dict[str, Any]:
    """What deployment needs to let the declared sources in, and no one else."""
    flow = next(flow for flow in platform_matrix().flows if flow.id == FLOW)
    let_in, problems = [], []
    for source in catalogue.sources if catalogue is not None else ():
        account = f"{ACCOUNT}{source.id}"
        if len(account) > LONGEST_ACCOUNT:
            most = LONGEST_ACCOUNT - len(ACCOUNT)
            problems.append(f"source `{source.id}`: its name is longer than {most} characters")
        if handed is None:
            problems.append(f"source `{source.id}`: no directory of public keys is given")
            continue
        keys, wrong = _keys(handed / f"{source.id}.pub")
        problems += wrong
        let_in.append({"source": source.id, "account": account, "keys": keys})
    if problems:
        raise DoorsError(problems)
    return {
        "port": flow.port,
        "group": GROUP,
        "incoming": INCOMING,
        "reports": REPORTS,
        "sources": let_in,
        # Whose patient numbers the table of correspondence will know.
        "numberings": sorted({source.numbering for source in catalogue.sources})
        if catalogue is not None
        else [],
    }


def render_doors(catalogue: Catalogue | None, handed: Path | None) -> str:
    return json.dumps(doors(catalogue, handed), indent=2, sort_keys=True) + "\n"
