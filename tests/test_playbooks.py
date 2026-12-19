"""What holds for every task the deployment runs, whichever role it belongs to."""

from __future__ import annotations

import configparser
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

DEPLOY = Path(__file__).parents[1] / "deploy"
# A Jinja expression that holds a quoted `\n`.
ESCAPED_BREAK = re.compile(r"\{\{[^}]*(?:'\\n'|\"\\n\")[^}]*\}\}")
# A mode that lets others read, write or enter: in octal, or as `o=`, `o+`, `a=`, `a+`.
OPEN_TO_OTHERS = re.compile(
    r"""\bmode:\s*["']?(?:(?:0o?)?[0-7]?[0-7]{2}[1-7]\b|[^"'\s]*\b[oa][=+][rwxX])"""
)
# Why others must read it, said on the same line for whoever reviews the mode.
WHY_OPEN = re.compile(r"#\s*NOSONAR - \S")


def lines(matching: Callable[[str], bool]) -> list[str]:
    """Where a line of the deployment's tasks matches."""
    return [
        f"{path.relative_to(DEPLOY)}:{number}"
        for path in sorted(DEPLOY.rglob("*.yml"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if matching(line)
    ]


def tasks(listed: Any) -> Iterator[dict[str, Any]]:
    """Every task of a list, those within blocks included."""
    for task in listed or []:
        if isinstance(task, dict):
            yield task
            for part in ("block", "rescue", "always"):
                yield from tasks(task.get(part))


def test_no_task_writes_a_line_break_from_within_an_expression() -> None:
    """A `'\\n'` inside `{{ }}` in a task reaches the file as a backslash and an `n`.

    A certificate bundle written that way was unreadable, and a file of trusted
    keys kept its first key only: what holds several lines is a template.
    """
    found = lines(lambda line: ESCAPED_BREAK.search(line) is not None)
    assert not found, found


def test_no_task_hands_a_command_its_environment() -> None:
    """Ansible writes a task's `environment` in the command sudo runs, and sudo logs it.

    A secret given that way reached the trace store: a command reads one on its
    standard input.
    """
    found = lines(lambda line: line.strip().startswith("environment:"))
    assert not found, found


def test_modules_reach_the_hosts_through_a_pipe() -> None:
    """Without pipelining, a module runs in a terminal that sudo records, results included.

    A task whose result is kept from the log (`no_log`) would have it in the
    store of sessions.
    """
    settings = configparser.ConfigParser()
    settings.read(DEPLOY / "ansible.cfg", encoding="utf-8")
    assert settings.getboolean("ssh_connection", "pipelining")


def test_nothing_is_open_to_others_unless_its_line_says_why() -> None:
    """What only root or a service's own account reads is closed to every other account.

    A unit stays open, since systemd shows it to anyone and warns when its file
    is hidden; so do the public root certificate and installed software. Each
    says so beside its mode.
    """
    found = lines(
        lambda line: OPEN_TO_OTHERS.search(line) is not None and not WHY_OPEN.search(line)
    )
    assert not found, found


def test_the_check_of_open_modes_sees_them() -> None:
    """The search above finds an open mode, in octal or symbolic form, and passes a closed one."""
    assert all(
        OPEN_TO_OTHERS.search(f"    mode: {mode}")
        for mode in (
            '"0644"',
            '"0755"',
            "0644",
            '"644"',
            '"0o604"',
            '"u=rw,o=r"',
            '"a+r"',
            '"2775"',
        )
    )
    assert not any(
        OPEN_TO_OTHERS.search(f"    mode: {mode}")
        for mode in (
            '"0600"',
            '"0750"',
            '"0640"',
            '"0700"',
            '"0500"',
            '"u=rw,g=r"',
            '"{{ item.mode }}"',
        )
    )


def test_a_download_is_asked_again_before_the_deployment_gives_up() -> None:
    """A publisher slow for a moment must not leave a site deployed halfway."""
    downloads = [
        task
        for path in sorted(DEPLOY.glob("roles/*/tasks/*.yml"))
        for task in tasks(yaml.safe_load(path.read_text(encoding="utf-8")))
        if "ansible.builtin.get_url" in task
    ]
    assert downloads
    for task in downloads:
        assert task["ansible.builtin.get_url"].get("timeout", 10) >= 30, task["name"]
        assert task.get("retries", 0) >= 3, task["name"]
        assert task.get("delay", 0) >= 5, task["name"]
        assert task.get("until") == f"{task['register']} is succeeded", task["name"]


def test_a_failure_on_one_host_stops_the_deployment_on_every_host() -> None:
    """A host that fails is left out of the plays that follow, and the others go on.

    The last play closes the servers to the account that deploys: a first
    deployment that failed on the services host went on to close the bastion,
    through which that account reached the services host to deploy again.
    """
    plays = yaml.safe_load((DEPLOY / "site.yml").read_text(encoding="utf-8"))
    assert plays
    going_on = [play["name"] for play in plays if play.get("any_errors_fatal") is not True]
    assert not going_on, going_on


def run_once_under_a_condition(listed: Any, conditioned: bool = False) -> Iterator[str]:
    """The tasks run once within a block that runs for some hosts only."""
    for task in listed or []:
        if not isinstance(task, dict):
            continue
        if task.get("run_once") and conditioned:
            yield task["name"]
        for part in ("block", "rescue", "always"):
            yield from run_once_under_a_condition(task.get(part), conditioned or "when" in task)


def test_what_a_role_reads_of_a_command_is_asked_before_any_host_is_touched() -> None:
    """A lookup that fails says the command's code, and loses its reason.

    The deployment first runs each command a role reads the site's
    declarations from, as a task, which tells the operator what it said.
    """
    asked = {
        tuple(re.findall(r"eds (\w+) (\w+)", line)[0])
        for path in DEPLOY.rglob("*.yml")
        for line in path.read_text(encoding="utf-8").splitlines()
        if "ansible.builtin.pipe" in line and "--inventory" in line
    }
    assert asked
    first, *_ = yaml.safe_load((DEPLOY / "site.yml").read_text(encoding="utf-8"))
    checks, sources, projects, officer = first["pre_tasks"]
    assert asked <= {tuple(words) for words in checks["loop"]}
    assert sources["ansible.builtin.import_role"] == {"name": "intake", "tasks_from": "check"}
    assert projects["ansible.builtin.import_role"] == {"name": "workspaces", "tasks_from": "check"}
    assert officer["ansible.builtin.import_role"] == {"name": "officer", "tasks_from": "check"}


def test_no_task_runs_once_within_a_block_that_skips_hosts() -> None:
    """A task run once runs for the play's first host: if the block skips that host, it never runs.

    Its directory of keys was never made, and the host that saves could not
    write its key there.
    """
    sample = [{"name": "b", "when": "x", "block": [{"name": "t", "run_once": True}]}]
    assert list(run_once_under_a_condition(sample)) == ["t"]
    found = [
        f"{path.relative_to(DEPLOY)}: {name}"
        for path in sorted(DEPLOY.glob("roles/*/tasks/*.yml"))
        for name in run_once_under_a_condition(yaml.safe_load(path.read_text(encoding="utf-8")))
    ]
    assert not found, found


ROLES = DEPLOY / "roles"
# A variable's name, unless the expression says what to take when nothing defines it.
VARIABLE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b(?!\s*\|\s*default\()")


class Reached:
    """What a play runs, as far as its files say: which roles it knows, and what it reads."""

    def __init__(self) -> None:
        # Roles whose defaults the whole play sees.
        self.known: set[str] = set()
        # Every file run, with the role it belongs to.
        self.read: set[tuple[str, Path]] = set()

    def role(self, asked: str | dict[str, str], *, static: bool) -> None:
        name = asked if isinstance(asked, str) else asked["name"]
        start = "main" if isinstance(asked, str) else asked.get("tasks_from", "main")
        if static:
            self.known.add(name)
        self.file(name, ROLES / name / "tasks" / f"{start.removesuffix('.yml')}.yml", static)

    def file(self, role: str, path: Path, static: bool) -> None:
        if (role, path) not in self.read:
            self.read.add((role, path))
            self.tasks(role, yaml.safe_load(path.read_text(encoding="utf-8")) or [], static)

    def tasks(self, role: str, held: list[dict[str, Any]], static: bool) -> None:
        for task in held:
            for part in ("block", "rescue", "always"):
                self.tasks(role, task.get(part, []), static)
            if asked := task.get("ansible.builtin.import_role"):
                self.role(asked, static=static)
            if asked := task.get("ansible.builtin.include_role"):
                self.role(asked, static=False)
            for word in ("import_tasks", "include_tasks"):
                if name := task.get(f"ansible.builtin.{word}"):
                    path = ROLES / role / "tasks" / name
                    self.file(role, path, static and word == "import_tasks")


def defaults_of_every_role() -> dict[str, tuple[str, str]]:
    """By variable, the role whose default it is, and what it is made of."""
    return {
        name: (path.parts[-3], str(value))
        for path in ROLES.glob("*/defaults/main.yml")
        for name, value in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).items()
    }


def unseen(play: dict[str, Any]) -> set[str]:
    """The defaults of another role that a play reads and that nothing in it brings."""
    reached, held = Reached(), defaults_of_every_role()
    for role in play.get("roles", []):
        reached.role(role, static=True)
    reached.tasks("", [*play.get("pre_tasks", []), *play.get("tasks", [])], static=True)
    missing = set()
    read = [
        (role, str(path.relative_to(ROLES)), path.read_text(encoding="utf-8"))
        for role, path in reached.read
    ]
    for role, where, text in [*read, ("", "the play itself", yaml.safe_dump(play))]:
        pending, seen = set(VARIABLE.findall(text)), set()
        while pending:
            name = pending.pop()
            if name in seen or name not in held:
                continue
            seen.add(name)
            owner, value = held[name]
            pending |= set(VARIABLE.findall(value))
            if owner != role and owner not in reached.known:
                missing.add(f"{where}: `{name}`, of `{owner}`")
    return missing


# What deploys a site, and what the proofs run on it.
PLAYBOOKS = sorted([*DEPLOY.glob("*.yml"), *Path(__file__).parent.glob("deployment/*.yml")])


@pytest.mark.parametrize("playbook", PLAYBOOKS, ids=lambda path: path.name)
def test_a_play_sees_every_default_it_reads(playbook: Path) -> None:
    """`include_role` keeps a role's defaults to itself; `import_role` shows them to the play."""
    plays = yaml.safe_load(playbook.read_text(encoding="utf-8"))
    if not isinstance(plays, list):
        pytest.skip("not a playbook")
    assert {play["name"]: unseen(play) for play in plays if unseen(play)} == {}
