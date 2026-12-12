"""Run on the machine that plays a source, by the deposit trial (`depositing.py`).

Reads one JSON request: where the door is, the account and its key, and the
made-up deposits to send, each with whether it should be loaded. Writes one
JSON answer: what the door let this source do besides depositing, and what
became of each deposit. Debian's own SSH client does the talking.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# One try lasts this long at most; an answer is asked for again this often.
TRY_SECONDS = 60
PAUSE_SECONDS = 10


def command(tool: str, request: dict[str, Any], *options: str) -> list[str]:
    port = "-P" if tool == "sftp" else "-p"
    held = [
        "BatchMode=yes",
        "IdentitiesOnly=yes",
        "StrictHostKeyChecking=accept-new",
        f"UserKnownHostsFile={request['scratch']}/known_hosts",
        "ConnectTimeout=10",
    ]
    settings = [word for setting in held for word in ("-o", setting)]
    account = f"{request['account']}@{request['address']}"
    return [tool, *settings, *options, "-i", request["key"], port, str(request["port"]), account]


def run(argv: list[str], given: str = "") -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603 - Debian's SSH client, with arguments of our own
            argv, input=given, capture_output=True, text=True, check=False, timeout=TRY_SECONDS
        )
    except subprocess.TimeoutExpired:
        return -1, ""
    return done.returncode, done.stdout


def sftp(request: dict[str, Any], *lines: str) -> tuple[bool, str]:
    """Whether the door did all that was asked, and what it listed."""
    # The batch comes from the standard input: it stops at the first refusal.
    asked = [*command("sftp", request)]
    asked[1:1] = ["-q", "-b", "-"]
    code, said = run(asked, "\n".join(lines) + "\n")
    return code == 0, said


def names(listed: str) -> list[str]:
    """What an `ls -1` listed: the batch's own lines, which sftp repeats, left out."""
    lines = [line.strip() for line in listed.splitlines()]
    return sorted(
        line.rpartition("/")[2] for line in lines if line and not line.startswith("sftp>")
    )


def send(request: dict[str, Any], name: str) -> bool:
    folder = Path(request["scratch"]) / name
    tables = sorted(file.name for file in folder.iterdir() if file.name != "manifest.json")
    # As the format asks: the manifest last.
    files = [f"put {folder}/{file} incoming/{name}/{file}" for file in [*tables, "manifest.json"]]
    return sftp(request, f"mkdir incoming/{name}", *files)[0]


def answer(request: dict[str, Any], name: str, until: float) -> dict[str, Any] | None:
    """The report a source reads, once it is there."""
    read = Path(request["scratch"]) / f"{name}.json"
    while time.monotonic() < until:
        if sftp(request, f"get reports/{name}.json {read}")[0]:
            report: dict[str, Any] = json.loads(read.read_text(encoding="utf-8"))
            return report
        time.sleep(PAUSE_SECONDS)
    return None


def main() -> None:
    request = json.loads(sys.argv[1])
    probe = Path(request["scratch"]) / "probe"
    probe.write_text("made up", encoding="utf-8")
    _, root = sftp(request, "ls -1 /")
    tried = {
        "sees": names(root),
        "runs a command": run([*command("ssh", request), "id"])[1].startswith("uid="),
        "opens a tunnel": run(command("ssh", request, "-W", f"{request['address']}:22"))[0] == 0,
        "writes beside its folder": sftp(request, f"put {probe} /probe")[0],
        "writes a report": sftp(request, f"put {probe} reports/probe")[0],
        "leaves a link": sftp(request, "symlink /etc/passwd incoming/link")[0],
        "comes in without its key": run(command("sftp", request | {"key": "/nonexistent"}), "ls\n")[
            0
        ]
        == 0,
    }
    until = time.monotonic() + request["wait"]
    sent = {name: send(request, name) for name in request["deposits"]}
    reports = {name: answer(request, name, until) for name in request["deposits"]}
    _, left = sftp(request, "ls -1 incoming")
    json.dump({"tried": tried, "sent": sent, "reports": reports, "left": names(left)}, sys.stdout)


if __name__ == "__main__":
    main()
