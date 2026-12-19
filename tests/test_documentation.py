"""What the documentation says of the repository is there."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from eds.administration.administrators import DEFAULT_HOURS, LONGEST_HOURS
from eds.backup.save import LONGEST_DAYS
from eds.intake.sources import LONGEST_RETENTION_YEARS
from eds.network.matrix import TOGETHER, Zone, platform_matrix
from eds.pki.emergency import LONGEST_EMERGENCY
from eds.projects.keeping import LASTS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURE = PROJECT_ROOT / "docs" / "architecture.md"
DECISIONS = sorted((PROJECT_ROOT / "docs" / "adr").glob("*.md"))
PAGES = [
    *PROJECT_ROOT.glob("*.md"),
    ARCHITECTURE,
    *DECISIONS,
    PROJECT_ROOT / "compliance/README.md",
]
# Where a page sends its reader in the repository: neither an address nor a place in itself.
LINK = re.compile(r"\]\((?!https?://|mailto:|#)([^)#]+)(?:#[^)]*)?\)")


def _links(page: Path) -> set[Path]:
    return {
        (page.parent / link).resolve() for link in LINK.findall(page.read_text(encoding="utf-8"))
    }


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.name)
def test_every_link_leads_somewhere(page: Path) -> None:
    assert sorted(str(link) for link in _links(page) if not link.exists()) == []


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.name)
def test_every_link_to_a_title_finds_it(page: Path) -> None:
    for link, title in re.findall(r"\]\((?!https?://)([^)#]*)#([^)]+)\)", page.read_text("utf-8")):
        text = (page.parent / link if link else page).read_text(encoding="utf-8")
        titles = re.findall(r"^#+ (.+)$", text, re.MULTILINE)
        assert title in {re.sub(r"[^\w -]", "", one.lower()).replace(" ", "-") for one in titles}


def _section(title: str) -> str:
    """What the page says under a title, up to the next one."""
    _, _, after = ARCHITECTURE.read_text(encoding="utf-8").partition(f"\n## {title}\n")
    assert after, title
    return after.partition("\n## ")[0]


def _names(text: str) -> set[str]:
    return set(re.findall(r"`([a-z]+)`", text))


def _runs(play: dict[str, Any]) -> set[str]:
    """The roles of a play, those that one of its tasks brings in included."""
    roles = {role if isinstance(role, str) else role["role"] for role in play.get("roles", [])}
    for task in play.get("tasks", []):
        for way in ("ansible.builtin.import_role", "ansible.builtin.include_role"):
            # What describes a role to another changes nothing on the host.
            if way in task and task[way].get("tasks_from") != "describe":
                roles.add(task[way]["name"])
    return roles


def _played() -> tuple[set[str], dict[str, set[str]]]:
    """The roles a deployment runs on every host, and those it runs on one zone's alone."""
    everywhere: set[str] = set()
    alone: dict[str, set[str]] = {zone.value: set() for zone in Zone}
    for play in yaml.safe_load((PROJECT_ROOT / "deploy" / "site.yml").read_text(encoding="utf-8")):
        zones = {pattern.partition("[")[0] for pattern in play["hosts"].split(":")}
        if zones == set(alone):
            everywhere |= _runs(play)
        else:
            for zone in zones:
                alone[zone] |= _runs(play)
    return everywhere, {zone: roles - everywhere for zone, roles in alone.items()}


def test_the_page_on_architecture_says_what_runs_in_each_zone() -> None:
    everywhere, alone = _played()
    zones = _section("Zones and hosts")
    rows = [line.split("|") for line in zones.splitlines() if line.startswith("| `")]
    assert {row[1].strip(" `"): _names(row[3]) for row in rows} == alone
    (every_host,) = (line for line in zones.splitlines() if line.startswith("Every host,"))
    named = {name for name in _names(every_host) if name not in set(Zone)}
    roles = {role.name for role in (PROJECT_ROOT / "deploy" / "roles").iterdir() if role.is_dir()}
    assert everywhere < named
    assert named.isdisjoint(set().union(*alone.values()))
    assert named | set().union(*alone.values()) == roles


def test_the_page_on_architecture_says_which_zones_may_share_a_host() -> None:
    said = {
        frozenset(_names(line.partition(":")[0]))
        for line in _section("Zones and hosts").splitlines()
        if line.startswith("- `")
    }
    assert said == TOGETHER


def _defaults(role: str) -> dict[str, Any]:
    held: dict[str, Any] = yaml.safe_load(
        (PROJECT_ROOT / "deploy" / "roles" / role / "defaults" / "main.yml").read_text("utf-8")
    )
    return held


def test_the_page_on_architecture_gives_the_figures_that_hold() -> None:
    """Each in its sentence: a limit that moves takes the page with it."""
    in_words = {
        1: "one", 4: "four", 7: "seven", 8: "eight", 10: "ten", 12: "twelve", 20: "twenty"
    }  # fmt: skip
    kept = _section("What is kept, and for how long")
    assert f"{in_words[LONGEST_RETENTION_YEARS]} years at most" in kept
    assert kept.count(f"{LONGEST_DAYS} days") == 2
    assert f"{_defaults('traces')['traces_retention_days']} days unless" in kept
    assert f"{in_words[LASTS.days]} days later at most" in kept
    people = _section("Who comes in, and how")
    hours = f"{in_words[DEFAULT_HOURS]} hours, {in_words[LONGEST_HOURS]} at most"
    assert f"an SSH certificate for {hours}" in people
    emergency = int(LONGEST_EMERGENCY.total_seconds() // 3600)
    assert f"for {in_words[emergency]} hours at most" in people
    week = int(_defaults("pki")["pki_certificate_lifetime"].removesuffix("h")) / 24
    assert week == 7
    assert "which live a week" in people
    rule = (PROJECT_ROOT / "src/eds/workspaces/migrations/0002_airlock.sql").read_text("utf-8")
    (fewest,) = re.findall(r"function airlock\.fewest\(\).*?select (\d+)::", rule, re.DOTALL)
    assert f"a count from 1 to {int(fewest) - 1}," in _section("What may leave a workspace")


def test_the_page_on_architecture_draws_who_speaks_to_whom() -> None:
    """Those of every host are in the sentence under the picture."""
    section = _section("What goes between them")
    drawn = re.findall(r"^  ([a-z-]+)(?:\[.*?\])? -- .+? --> ([a-z-]+)", section, re.MULTILINE)
    assert len(drawn) == section.count("-->")
    matrix = platform_matrix()
    one_by_one = {
        (flow.source, flow.destination)
        for flow in matrix.flows
        if "platform" not in (flow.source, flow.destination)
    }
    assert set(drawn) == one_by_one
    of_every_host = {
        (flow.source, flow.destination)
        for flow in matrix.flows
        if "platform" in (flow.source, flow.destination)
    }
    assert of_every_host == {
        ("admin", "platform"),
        ("platform", "services"),
        ("platform", "dns"),
        ("platform", "ntp"),
        ("platform", "package-mirror"),
    }
    (every_host,) = (line for line in section.splitlines() if line.startswith("Every host also "))
    for said in ("`services`", "from `admin`", "for names, the time and Debian's packages"):
        assert said in every_host


def test_the_page_on_architecture_names_every_area_of_the_code() -> None:
    (row,) = (
        line
        for line in _section("Where things are").splitlines()
        if line.startswith("| `src/eds/`")
    )
    areas = {area.parent.name for area in (PROJECT_ROOT / "src" / "eds").glob("*/__init__.py")}
    assert _names(row) - {"eds"} == areas


def test_the_page_on_architecture_leads_to_every_decision_that_holds() -> None:
    linked = _links(ARCHITECTURE)
    for decision in DECISIONS:
        status = decision.read_text(encoding="utf-8").splitlines()[2]
        assert status.startswith("Status: "), decision.name
        holds = not status.startswith("Status: superseded by")
        assert (decision.resolve() in linked) is holds, decision.name


def test_the_readme_counts_and_names_every_role() -> None:
    text = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    _, _, after = text.partition(" Ansible roles** under")
    named = re.findall(r"^  - `([a-z]+)`:", after.partition("\n- **")[0], re.MULTILINE)
    roles = {role.name for role in (PROJECT_ROOT / "deploy" / "roles").iterdir() if role.is_dir()}
    assert sorted(named) == sorted(roles)
    in_words = {15: "Fifteen", 16: "Sixteen", 17: "Seventeen", 18: "Eighteen", 19: "Nineteen"}
    assert f"**{in_words[len(roles)]} Ansible roles** under" in text
