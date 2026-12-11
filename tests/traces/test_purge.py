from __future__ import annotations

import ast
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from eds.traces import purge as purge_module
from eds.traces.purge import LONGEST, SHORTEST, RetentionError, expired, main, purge, retention

TODAY = date(2026, 12, 10)


def store(root: Path, days_ago: list[int], host: str = "192.0.2.13") -> Path:
    (root / host).mkdir(parents=True, exist_ok=True)
    for age in days_ago:
        (root / host / f"{TODAY - timedelta(days=age)}.log").write_text("trace\n", encoding="utf-8")
    return root


def days_kept(root: Path) -> list[int]:
    return sorted((TODAY - date.fromisoformat(file.stem)).days for file in root.glob("*/*.log"))


@pytest.mark.parametrize("days", [0, 30, SHORTEST - 1, LONGEST + 1, 365, 730])
def test_a_retention_outside_six_months_to_a_year_is_refused(days: int, tmp_path: Path) -> None:
    with pytest.raises(RetentionError, match="between 185 and 364 days"):
        retention(days)
    kept = store(tmp_path, [0, 400])
    with pytest.raises(RetentionError):
        purge(kept, days, TODAY)
    assert days_kept(kept) == [0, 400]


@pytest.mark.parametrize("days", [SHORTEST, 300, LONGEST])
def test_a_retention_within_bounds_is_accepted(days: int) -> None:
    assert retention(days) == days


def test_a_retention_leaves_room_for_the_copies_of_traces() -> None:
    assert retention(LONGEST - 63, copies=63) == LONGEST - 63
    with pytest.raises(RetentionError, match="keep traces 301 days at most"):
        retention(LONGEST - 62, copies=63)
    assert main(["--days", "302", "--copies", "63"]) == 2
    assert main(["--days", "301", "--copies", "63"]) == 0


def test_the_bounds_are_six_months_and_a_year() -> None:
    longest_six_months = max(
        (date(2027 + (month + 5) // 12, (month + 5) % 12 + 1, 1) - date(2027, month, 1)).days
        for month in range(1, 13)
    )
    # A day's last trace goes a day short of the retention; its first waits up to a day more.
    assert longest_six_months == SHORTEST - 1
    assert LONGEST + 1 == 365


def test_a_day_is_dropped_once_older_than_the_retention_and_not_before(tmp_path: Path) -> None:
    kept = store(tmp_path, [0, 1, 183, 299, 300, 301, 500])
    store(tmp_path, [299, 300], host="192.0.2.14")
    dropped = purge(kept, 300, TODAY)
    assert len(dropped) == 4
    assert days_kept(kept) == [0, 1, 183, 299, 299]
    assert purge(kept, 300, TODAY) == []


def test_only_trace_files_are_dropped(tmp_path: Path) -> None:
    kept = store(tmp_path, [400])
    for name in ("notes.log", "2025-01-01.txt", "2025-13-45.log"):
        (kept / "192.0.2.13" / name).write_text("kept\n", encoding="utf-8")
    (kept / "2025-01-01.log").write_text("not in a host's directory\n", encoding="utf-8")
    assert [file.name for file in expired(kept, 300, TODAY)] == [
        f"{TODAY - timedelta(days=400)}.log"
    ]
    purge(kept, 300, TODAY)
    assert sorted(file.name for file in kept.rglob("*") if file.is_file()) == [
        "2025-01-01.log",
        "2025-01-01.txt",
        "2025-13-45.log",
        "notes.log",
    ]


def test_the_command_purges_or_says_why_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kept = store(tmp_path / "traces", [0, 1000])
    assert main(["--store", str(kept), "--days", "364"]) == 0
    assert capsys.readouterr().out == f"{kept}: dropped 1 day of traces older than 364 days\n"
    store(kept, [500, 600])
    assert main(["--store", str(kept), "--days", "364"]) == 0
    assert capsys.readouterr().out == f"{kept}: dropped 2 days of traces older than 364 days\n"
    assert days_kept(kept) == [0]
    assert main(["--store", str(kept), "--days", "364"]) == 0
    assert capsys.readouterr().out == f"{kept}: nothing to drop, no trace is older than 364 days\n"

    assert main(["--store", str(kept), "--days", "30"]) == 2
    assert "between 185 and 364 days" in capsys.readouterr().err
    assert main(["--days", "30"]) == 2
    assert "between 185 and 364 days" in capsys.readouterr().err
    assert main(["--days", "200"]) == 0
    assert capsys.readouterr().out == "traces are kept 200 days\n"
    assert days_kept(kept) == [0]
    assert main(["--store", str(tmp_path / "absent"), "--days", "200"]) == 2
    assert "no trace store at" in capsys.readouterr().err


def sessions(root: Path, days_ago: list[int], host: str = "eds") -> Path:
    """A store of recorded sessions: a directory per host and per day, a session in each."""
    for age in days_ago:
        session = root / host / str(TODAY - timedelta(days=age)) / "alice-martin-101500-AbC123"
        session.mkdir(parents=True)
        for name in ("log", "log.json", "timing", "ttyout"):
            (session / name).write_text("recorded\n", encoding="utf-8")
    return root


def session_days_kept(root: Path) -> list[int]:
    return sorted(
        (TODAY - date.fromisoformat(day.name)).days
        for day in root.glob("*/*")
        if (day / "alice-martin-101500-AbC123").is_dir()
    )


def test_a_day_of_recorded_sessions_is_dropped_whole_once_older_than_the_retention(
    tmp_path: Path,
) -> None:
    kept = sessions(tmp_path, [0, 299, 300, 301, 500])
    (kept / "eds" / "notes").mkdir()
    (kept / "eds" / "2025-13-45").mkdir()
    dropped = purge(kept, 300, TODAY)
    assert len(dropped) == 3
    assert session_days_kept(kept) == [0, 299]
    assert (kept / "eds" / "notes").is_dir()
    assert (kept / "eds" / "2025-13-45").is_dir()


def test_a_link_in_a_store_is_never_followed(tmp_path: Path) -> None:
    elsewhere = sessions(tmp_path / "elsewhere", [500])
    kept = tmp_path / "store"
    (kept / "eds").mkdir(parents=True)
    old = str(TODAY - timedelta(days=500))
    (kept / "eds" / old).symlink_to(elsewhere / "eds" / old, target_is_directory=True)
    (kept / "nom").symlink_to(elsewhere / "eds", target_is_directory=True)
    assert purge(kept, 300, TODAY) == []
    assert session_days_kept(elsewhere) == [500]


def test_every_store_a_host_keeps_is_purged_with_the_same_retention(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    traces = store(tmp_path / "traces", [0, 400])
    recorded = sessions(tmp_path / "sessions", [0, 400])
    held = sessions(tmp_path / "sessions-held", [400], host="nom")
    stores = ["--store", str(traces), "--store", str(recorded), "--store", str(held)]
    assert main([*stores, "--days", "364"]) == 0
    said = capsys.readouterr().out.splitlines()
    assert said == [
        f"{root}: dropped 1 day of traces older than 364 days" for root in (traces, recorded, held)
    ]
    assert days_kept(traces) == [0]
    assert session_days_kept(recorded) == [0]
    assert session_days_kept(held) == []


def test_a_missing_store_is_said_and_the_others_are_purged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    traces = store(tmp_path / "traces", [400])
    absent = tmp_path / "absent"
    assert main(["--store", str(absent), "--store", str(traces), "--days", "364"]) == 2
    printed = capsys.readouterr()
    assert f"no trace store at {absent}" in printed.err
    assert days_kept(traces) == []


def test_the_purge_runs_as_the_script_a_host_is_given(tmp_path: Path) -> None:
    kept = store(tmp_path / "traces", [0, 1000])
    done = subprocess.run(  # noqa: S603 - this interpreter, on the product's own file
        [sys.executable, purge_module.__file__, "--store", str(kept), "--days", "364"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert days_kept(kept) == [0]


def test_the_purge_runs_on_a_host_with_the_standard_library_alone() -> None:
    source = Path(purge_module.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= sys.stdlib_module_names
