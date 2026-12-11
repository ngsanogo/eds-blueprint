from __future__ import annotations

import ast
import json
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from eds.backup import save as save_module
from eds.backup.save import (
    ENCRYPTION,
    HASH,
    KEY_DERIVATION,
    LONGEST_DAYS,
    BackupError,
    Dump,
    Host,
    Settings,
    compare,
    describe,
    expired,
    main,
    moment,
    month_before,
    month_of,
    prepare,
    rehearse,
    restore,
    save,
    unreadable,
)

NOW = datetime(2026, 12, 11, 2, 0, tzinfo=UTC)
WORD = "made-up-repository-password"


class Site:
    """A storage and the repositories on it, as Kopia and SFTP would show them."""

    def __init__(self, months: Sequence[str] = ()) -> None:
        self.months = set(months)
        self.snapshots: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.blobs: dict[str, list[dict[str, Any]]] = {}
        self.contents: dict[str, bytes] = {}
        self.calls: list[list[str]] = []
        self.inputs: list[bytes | None] = []
        self.envs: list[dict[str, str]] = []
        self.refuse: set[str] = set()

    def __call__(
        self, argv: Sequence[str], env: dict[str, str], stdin: bytes | None
    ) -> subprocess.CompletedProcess[bytes]:
        argv = list(argv)
        self.calls.append(argv)
        self.inputs.append(stdin)
        self.envs.append(env)
        program = Path(argv[0]).name
        if program == "sftp":
            return self._sftp((stdin or b"").decode())
        if program == "kopia":
            return self._kopia(argv[1:])
        if program in self.refuse:
            return self._answer(returncode=1, stderr=f"{program}: refused\n")
        return self._answer(stdout=b"dumped " + " ".join(argv).encode())

    @staticmethod
    def _answer(
        stdout: bytes = b"", returncode: int = 0, stderr: str = ""
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess([], returncode, stdout, stderr.encode())

    def _sftp(self, batch: str) -> subprocess.CompletedProcess[bytes]:
        if "sftp" in self.refuse:
            return self._answer(returncode=255, stderr="Permission denied (publickey).\n")
        out = []
        for line in batch.splitlines():
            command, _, path = line.lstrip("-").partition(" ")
            if command == "ls":
                out.append(f"sftp> {line}")
                out += [f"/repository/{month}" for month in sorted(self.months)] + [
                    "/repository/notes"
                ]
            elif command == "rmdir":
                self.months.discard(path.rsplit("/", 1)[-1])
            elif command == "mkdir" and path.count("/") == 2:
                self.months.add(path.rsplit("/", 1)[-1])
        return self._answer(stdout="\n".join(out).encode())

    def _month(self, argv: list[str]) -> str:
        config = next(arg for arg in argv if arg.startswith("--config-file="))
        return Path(config.partition("=")[2]).stem

    def _kopia(self, argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        month = self._month(argv)
        config = Path(next(a for a in argv if a.startswith("--config-file=")).partition("=")[2])
        words = [arg for arg in argv if not arg.startswith("--")]
        if "kopia" in self.refuse:
            return self._answer(returncode=1, stderr="ERROR unable to connect: handshake failed\n")
        if words[:2] == ["repository", "create"]:
            if b"created" in self.contents.get(month, b""):
                return self._answer(returncode=1, stderr="ERROR found existing data in storage\n")
            self.contents[month] = b"created"
            config.write_text("{}", encoding="utf-8")
            return self._answer()
        if words[:2] == ["repository", "connect"]:
            if month not in self.contents:
                return self._answer(returncode=1, stderr="ERROR repository not initialized\n")
            config.write_text("{}", encoding="utf-8")
            return self._answer()
        if words[:2] == ["policy", "set"]:
            return self._answer()
        if words[:2] == ["snapshot", "create"]:
            taken = {
                "id": f"{month}-{len(self.calls)}",
                "startTime": "2026-12-11T02:00:00.123456789Z",
            }
            self.snapshots.setdefault((month, words[2]), []).append(taken)
            return self._answer()
        if words[:2] == ["snapshot", "list"]:
            return self._answer(json.dumps(self.snapshots.get((month, words[2]), [])).encode())
        if words[:2] == ["snapshot", "verify"]:
            return self._answer()
        if words[:2] == ["snapshot", "restore"]:
            Path(words[3]).mkdir(parents=True)
            (Path(words[3]) / "restored").write_text(words[2], encoding="utf-8")
            return self._answer()
        if words[:2] == ["repository", "status"]:
            content = {"contentFormat": {"encryption": ENCRYPTION, "hash": HASH}}
            return self._answer(json.dumps(content).encode())
        if words[:2] == ["blob", "show"]:
            if words[2] == "kopia.repository":
                return self._answer(json.dumps({"keyAlgo": KEY_DERIVATION}).encode())
            return self._answer(self.contents[words[2]])
        if words[:2] == ["blob", "list"]:
            return self._answer(json.dumps(self.blobs.get(month, [])).encode())
        raise AssertionError(f"unexpected kopia call {argv}")


def settings_file(root: Path, *, dumps: bool = True, **changed: Any) -> Path:
    (root / "password").write_text(f"{WORD}\n", encoding="utf-8")
    sources = [root / "store", root / "traces"]
    for source in sources:
        source.mkdir(exist_ok=True)
    data: dict[str, Any] = {
        "kopia": "/usr/bin/kopia",
        "ssh": "/usr/bin/ssh",
        "sftp": "/usr/bin/sftp",
        "storage": {"host": "192.0.2.22", "port": 22, "account": "svc", "path": "/repository/"},
        "key": str(root / "storage-key"),
        "known_hosts": str(root / "known_hosts"),
        "password": str(root / "password"),
        "state": str(root / "state"),
        "cache": str(root / "cache"),
        "rehearsal": str(root / "rehearsal"),
        "verify_percent": 10,
        "sources": [str(source) for source in sources],
        "dumps": [
            {"argv": ["pg_dump", "--format=custom", "keycloak"], "into": str(root / "dumps" / "db")}
        ]
        if dumps
        else [],
    } | changed
    file = root / "settings.json"
    file.write_text(json.dumps(data), encoding="utf-8")
    return file


def host_of(root: Path, site: Site, **changed: Any) -> Host:
    return Host(Settings.read(settings_file(root, **changed)), site)


def kopia_calls(site: Site, *words: str) -> list[list[str]]:
    return [
        call
        for call in site.calls
        if Path(call[0]).name == "kopia" and call[1 : 1 + len(words)] == list(words)
    ]


@pytest.mark.parametrize(
    ("month", "before"), [("2026-12", "2026-11"), ("2027-01", "2026-12"), ("2026-10", "2026-09")]
)
def test_the_month_before_crosses_years(month: str, before: str) -> None:
    assert month_before(month) == before


def test_the_month_is_counted_in_utc() -> None:
    late_in_paris = datetime(2026, 12, 31, 23, 30, tzinfo=UTC) - timedelta(hours=-1)
    assert month_of(datetime(2026, 12, 31, 23, 30, tzinfo=UTC)) == "2026-12"
    assert month_of(late_in_paris) == "2027-01"


def test_only_months_older_than_the_one_before_expire() -> None:
    on_storage = ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "notes", "2026-13"]
    assert expired(on_storage, "2026-12") == ["2026-08", "2026-09", "2026-10"]
    assert expired(["2026-11", "2026-12"], "2027-01") == ["2026-11"]
    assert expired(["2026-12"], "2026-12") == []


def test_nothing_stays_on_the_storage_longer_than_the_bound() -> None:
    """A byte saved on the first night of a month goes at the first run two months later."""
    for year in (2026, 2027, 2028):
        for number in range(1, 13):
            written = datetime(year, number, 1, 0, 0, tzinfo=UTC)
            gone = written
            while month_of(written) not in expired([month_of(written)], month_of(gone)):
                gone += timedelta(days=1)
            # The run of that night can be late by up to a day.
            assert (gone - written).days + 1 <= LONGEST_DAYS


def test_kopias_times_are_read_with_their_nanoseconds() -> None:
    assert moment("2026-12-11T08:08:21.665070527+01:00") == datetime(
        2026, 12, 11, 7, 8, 21, 665070, tzinfo=UTC
    )
    assert moment("2026-12-11T07:08:21.787103Z").tzinfo is not None


def test_a_night_makes_the_months_repository_saves_checks_and_deletes_old_months(
    tmp_path: Path,
) -> None:
    site = Site(months=["2026-09", "2026-10", "2026-11"])
    host = host_of(tmp_path, site)

    assert save(host, NOW) == []

    assert site.months == {"2026-11", "2026-12"}
    made = kopia_calls(site, "repository", "create")[0]
    assert f"--encryption={ENCRYPTION}" in made
    assert f"--block-hash={HASH}" in made
    assert f"--format-block-key-derivation-algorithm={KEY_DERIVATION}" in made
    assert "--path=/repository/2026-12" in made
    assert "--no-persist-credentials" in made
    assert "--external" in made
    assert "--ssh-command=/usr/bin/ssh" in made
    assert (
        f"--ssh-args=-p 22 -i {tmp_path}/storage-key -o IdentitiesOnly=yes "
        f"-o UserKnownHostsFile={tmp_path}/known_hosts -o GlobalKnownHostsFile=/dev/null "
        "-o StrictHostKeyChecking=yes -o BatchMode=yes -o ConnectTimeout=30"
    ) in made
    assert [call[3] for call in kopia_calls(site, "snapshot", "create")] == [
        str(tmp_path / "store"),
        str(tmp_path / "traces"),
    ]
    assert kopia_calls(site, "snapshot", "verify")[0][3] == "--verify-files-percent=10"
    assert (tmp_path / "dumps" / "db").read_bytes() == b"dumped pg_dump --format=custom keycloak"


def test_the_password_never_reaches_a_command_line(tmp_path: Path) -> None:
    site = Site()
    save(host_of(tmp_path, site), NOW)
    assert all(WORD not in " ".join(call) for call in site.calls)
    assert all(env["KOPIA_PASSWORD"] == WORD for env in site.envs)
    assert all(env["KOPIA_CHECK_FOR_UPDATES"] == "false" for env in site.envs)


def test_a_repository_already_made_on_the_storage_is_reached_again(tmp_path: Path) -> None:
    site = Site()
    site.contents["2026-12"] = b"created"
    host = host_of(tmp_path, site)

    host.connect("2026-12", make=True)

    assert kopia_calls(site, "repository", "connect")
    assert not kopia_calls(site, "policy", "set")
    assert host.config("2026-12").is_file()


def test_a_storage_that_refuses_the_host_is_named(tmp_path: Path) -> None:
    site = Site()
    site.refuse.add("kopia")
    host = host_of(tmp_path, site)

    with pytest.raises(BackupError, match=r"as `svc` on 192\.0\.2\.22:22: .*handshake failed"):
        host.connect("2026-12", make=True)
    assert not host.config("2026-12").exists()


def test_a_failed_dump_leaves_the_last_good_one_and_fails_the_night(tmp_path: Path) -> None:
    site = Site()
    (tmp_path / "dumps").mkdir()
    (tmp_path / "dumps" / "db").write_bytes(b"last night")
    site.refuse.add("pg_dump")

    failed = save(host_of(tmp_path, site), NOW)

    assert failed == [f"`pg_dump` failed for {tmp_path / 'dumps' / 'db'}: pg_dump: refused"]
    assert (tmp_path / "dumps" / "db").read_bytes() == b"last night"
    assert list((tmp_path / "dumps").iterdir()) == [tmp_path / "dumps" / "db"]
    assert len(kopia_calls(site, "snapshot", "create")) == 2


def test_a_dump_is_for_root_alone(tmp_path: Path) -> None:
    into = tmp_path / "dumps" / "db"
    prepare(Dump(argv=("pg_dump",), into=into), Site(), {})
    assert into.stat().st_mode & 0o777 == 0o600
    assert into.parent.stat().st_mode & 0o777 == 0o700


def test_a_missing_source_fails_the_night_but_not_the_others(tmp_path: Path) -> None:
    site = Site()
    host = host_of(tmp_path, site, dumps=False)
    (tmp_path / "traces").rmdir()

    assert save(host, NOW) == [f"{tmp_path / 'traces'} does not exist: nothing saved of it"]
    assert len(kopia_calls(site, "snapshot", "create")) == 1


def test_a_restore_takes_the_latest_snapshot_and_falls_back_on_the_month_before(
    tmp_path: Path,
) -> None:
    site = Site()
    site.contents["2026-11"] = b"created"
    source = str(tmp_path / "store")
    site.snapshots[("2026-11", source)] = [
        {"id": "late", "startTime": "2026-11-30T02:00:00Z"},
        {"id": "early", "startTime": "2026-11-01T02:00:00Z"},
    ]
    host = host_of(tmp_path, site)

    done = restore(host, Path(source), tmp_path / "apart", NOW)

    assert done == {"source": source, "month": "2026-11", "taken": "2026-11-30T02:00:00Z"}
    assert (tmp_path / "apart" / "restored").read_text(encoding="utf-8") == "late"
    assert not kopia_calls(site, "repository", "create")


def test_a_restore_without_any_backup_says_so(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match=r"no backup of .* this month or the one before"):
        restore(host_of(tmp_path, Site()), tmp_path / "store", tmp_path / "apart", NOW)


def test_describe_reports_how_the_repository_is_made_and_what_it_holds(tmp_path: Path) -> None:
    site = Site(months=["2026-11"])
    host = host_of(tmp_path, site, dumps=False)
    save(host, NOW)

    described = describe(host, NOW)

    assert described["month"] == "2026-12"
    assert described["months"] == ["2026-11", "2026-12"]
    assert (described["encryption"], described["hash"]) == (ENCRYPTION, HASH)
    assert described["key_derivation"] == KEY_DERIVATION
    assert described["snapshots"][str(tmp_path / "store")] == ["2026-12-11T02:00:00.123456789Z"]


def test_unreadable_looks_at_every_file_stored_since(tmp_path: Path) -> None:
    site = Site()
    host = host_of(tmp_path, site, dumps=False)
    host.connect("2026-12", make=True)
    site.blobs["2026-12"] = [
        {"id": "pold", "timestamp": "2026-12-10T02:00:00Z"},
        {"id": "pnew", "timestamp": "2026-12-11T02:00:01.5Z"},
        {"id": "xindex", "timestamp": "2026-12-11T02:00:01Z"},
    ]
    site.contents |= {"pold": b"...needle...", "pnew": b"\x8f\x01ciphertext", "xindex": b"\x02ix"}

    since = datetime(2026, 12, 11, 2, 0, tzinfo=UTC)
    assert unreadable(host, since, b"needle", NOW) == {"blobs": 2, "bytes": 15, "found": False}
    site.contents["pnew"] = b"in the clear: needle"
    assert unreadable(host, since, b"needle", NOW)["found"] is True
    # Whatever kind of file the run sent.
    site.contents |= {"pnew": b"\x8f\x01ciphertext", "xindex": b"index: needle"}
    assert unreadable(host, since, b"needle", NOW)["found"] is True


@pytest.mark.parametrize(
    "changed",
    [
        {"verify_percent": 101},
        {"sources": []},
        {"sources": ["relative/path"]},
        {"storage": {}},
        {"key": "/etc/a key"},
        {"rehearsal": "relative"},
    ],
)
def test_settings_that_make_no_sense_are_refused(tmp_path: Path, changed: dict[str, Any]) -> None:
    with pytest.raises(BackupError):
        Settings.read(settings_file(tmp_path, **changed))


def test_the_command_line_says_what_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = Site()
    site.refuse.add("sftp")
    file = settings_file(tmp_path)

    assert main(["run"], runner=site, settings=file) == 1
    assert "cannot list /repository on the storage: Permission denied" in capsys.readouterr().err


def test_the_tool_runs_on_a_host_with_the_standard_library_alone() -> None:
    tree = ast.parse(Path(save_module.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert imported <= {
        "__future__",
        "argparse",
        "collections",
        "dataclasses",
        "datetime",
        "hashlib",
        "json",
        "os",
        "pathlib",
        "re",
        "shutil",
        "subprocess",
        "sys",
        "tempfile",
        "typing",
    }


def test_a_rehearsal_tells_same_grown_changed_gone_and_new_files(tmp_path: Path) -> None:
    live, apart = tmp_path / "live", tmp_path / "apart"
    for root in (live, apart):
        (root / "days").mkdir(parents=True)
    (apart / "same").write_bytes(b"kept")
    (live / "same").write_bytes(b"kept")
    (apart / "days" / "today.log").write_bytes(b"line 1\n")
    (live / "days" / "today.log").write_bytes(b"line 1\nline 2\n")
    (apart / "changed").write_bytes(b"before")
    (live / "changed").write_bytes(b"after!")
    (apart / "gone").write_bytes(b"purged since")
    (live / "new").write_bytes(b"made since")

    assert compare(live, apart) == {
        "same": 1,
        "grown": 1,
        "changed": ["changed"],
        "gone": ["gone"],
        "new": ["new"],
    }


def test_a_rehearsal_of_a_file_compares_that_file(tmp_path: Path) -> None:
    (tmp_path / "live.json").write_bytes(b"{}")
    (tmp_path / "apart").write_bytes(b"{}")
    assert compare(tmp_path / "live.json", tmp_path / "apart")["same"] == 1


def test_a_rehearsal_restores_every_source_apart(tmp_path: Path) -> None:
    site = Site()
    host = host_of(tmp_path, site, dumps=False)
    save(host, NOW)

    done = rehearse(host, NOW)

    assert [entry["source"] for entry in done] == [
        str(tmp_path / "store"),
        str(tmp_path / "traces"),
    ]
    assert all(entry["month"] == "2026-12" for entry in done)
    assert done[0]["apart"] == str(tmp_path / "rehearsal" / "0")
    assert (tmp_path / "rehearsal").stat().st_mode & 0o777 == 0o700
    with pytest.raises(BackupError, match="a directory of its own"):
        rehearse(host, NOW)


def test_a_rehearsal_refuses_a_link_in_place_of_its_directory(tmp_path: Path) -> None:
    host = host_of(tmp_path, Site(), dumps=False)
    (tmp_path / "rehearsal").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(BackupError, match="a directory of its own"):
        rehearse(host, NOW)
    assert not (tmp_path / "elsewhere").exists()


def test_a_rehearsal_refuses_a_directory_others_write_in(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    host = host_of(tmp_path, Site(), dumps=False, rehearsal=str(shared / "rehearsal"))
    with pytest.raises(BackupError, match="another account"):
        rehearse(host, NOW)
    assert not (shared / "rehearsal").exists()


def test_settings_another_account_may_write_are_refused(tmp_path: Path) -> None:
    file = settings_file(tmp_path)
    file.chmod(0o664)
    with pytest.raises(BackupError, match="another account"):
        Settings.read(file)
