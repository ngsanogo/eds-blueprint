"""The data-protection officer is told of each emergency, by a relay that speaks TLS."""

from __future__ import annotations

import asyncio
import email
import email.policy
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import SMTP, Envelope, Session
from psycopg import errors
from pydantic import ValidationError

from eds.intake.settings import Server
from eds.intake.transit import Said
from eds.nominative.requests import Purpose, ask, request, to_tell, told
from eds.pki import policy
from eds.reidentification import officer
from eds.reidentification.officer import (
    Certificate,
    Encryption,
    Mail,
    MailError,
    RelayServer,
    _give,
    check,
    tell_officer,
    trusting,
)
from tests.nominative.asking import ASKS, DECIDES
from tests.nominative.test_requests import Table, table
from tests.reidentification.certificates import Root

__all__ = ["table"]

RELAY, SENDER, OFFICER = "localhost", "eds@example.org", "delegue@example.org"
REFUSED = "ailleurs@example.org"
# What the host shows a relay: the fixture `shown`.
SHOWN = Certificate(Path(), Path())
SUMMER = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)


class Relay:
    """The hospital's relay: what it took, and what it does not take."""

    def __init__(self, certificate: Path, key: Path, encryption: Encryption) -> None:
        self.taken: list[EmailMessage] = []
        self.broken = False
        # What it will not have in a message, as a filter would, and what it does then;
        # and how long it thinks of one, or of anything else it is told.
        self.refuses = ""
        self.then = "refuse"
        self.thinks = 0.0
        self.dawdles: dict[str, float] = {}
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(certificate, key)
        self.encryption = encryption
        self.port = 0

    async def handle_MAIL(  # noqa: N802 - the name the library calls
        self, _server: SMTP, _session: Session, envelope: Envelope, address: str, options: Any
    ) -> str:
        await asyncio.sleep(self.dawdles.get("MAIL", 0))
        if address == REFUSED:
            return "550 5.7.1 not from there"
        envelope.mail_from = address
        envelope.mail_options.extend(options)
        return "250 OK"

    async def handle_RCPT(  # noqa: N802 - the name the library calls
        self, _server: SMTP, _session: Session, envelope: Envelope, address: str, _options: Any
    ) -> str:
        if address == REFUSED:
            return "550 5.1.1 nobody here by the name of Exemple"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_QUIT(  # noqa: N802 - the name the library calls
        self, _server: SMTP, _session: Session, _envelope: Envelope
    ) -> str:
        await asyncio.sleep(self.dawdles.get("QUIT", 0))
        return "221 bye"

    async def handle_DATA(  # noqa: N802 - the name the library calls
        self, server: SMTP, session: Session, envelope: Envelope
    ) -> str:
        if self.broken:
            return "451 4.3.0 try again later"
        await asyncio.sleep(self.thinks)
        assert session.ssl is not None or self.encryption is Encryption.TLS
        assert isinstance(envelope.content, bytes)
        message = email.message_from_bytes(envelope.content, policy=email.policy.default)
        assert isinstance(message, EmailMessage)
        # Any relay takes it, whatever it says of the letters it knows.
        assert envelope.content.isascii()
        if self.refuses and self.refuses in message.get_content():
            match self.then:
                case "close":
                    return "421 4.7.0 closing"
                case "hang up":
                    assert isinstance(server.transport, asyncio.Transport)
                    server.transport.abort()
                case "say nothing":
                    await asyncio.sleep(3)
            return "554 5.7.1 refused by Exemple's filter"
        self.taken.append(message)
        return "250 OK"

    def mail(self, root: Path | None, officer: str = OFFICER, host: str = RELAY) -> Mail:
        relay = RelayServer(host=host, port=self.port)
        return Mail(
            relay=relay, encryption=self.encryption, root=root, sender=SENDER, officer=officer
        )


@contextmanager
def _listening(relay: Relay, *, offers: bool = True) -> Iterator[Relay]:
    held: dict[str, Any] = {}
    if relay.encryption is Encryption.TLS:
        held = {"ssl_context": relay.context}
    elif offers:
        held = {"tls_context": relay.context, "require_starttls": True}
    with socket.create_server(("127.0.0.1", 0)) as free:
        relay.port = free.getsockname()[1]
    controller = Controller(relay, hostname="127.0.0.1", port=relay.port, **held)
    controller.start()
    try:
        yield relay
    finally:
        controller.stop()


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Root:
    return Root(tmp_path_factory.mktemp("hospital"))


@pytest.fixture(scope="module")
def shown(tmp_path_factory: pytest.TempPathFactory) -> Certificate:
    """The host's certificate, which the platform's own authority signs."""
    return Certificate(*Root(tmp_path_factory.mktemp("platform")).sign("intake"))


@pytest.fixture(autouse=True)
def _shows(shown: Certificate, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f"{__name__}.SHOWN", shown)


@pytest.fixture(params=list(Encryption))
def relay(request: pytest.FixtureRequest, root: Root) -> Iterator[Relay]:
    with _listening(Relay(*root.sign(RELAY), request.param)) as held:
        yield held


def emergency(table: Table, reference: str = "URG-2026/3", *, accepted: bool = True) -> int:
    number = ask(
        table.team,
        table.keys,
        ASKS,
        Purpose.MEDICAL_EMERGENCY,
        reference,
        pseudonyms=[table.first, table.second],
    )
    table.decide(number, accepted=accepted)
    return number


def tell(table: Table, mail: Mail, at: datetime = SUMMER) -> list[Said]:
    return list(tell_officer(mail, SHOWN, table.writes, lambda: at))


def test_the_officer_is_told_of_an_emergency_once(table: Table, relay: Relay, root: Root) -> None:
    mail = relay.mail(root.path)
    table.decide(table.ask(table.first))
    assert tell(table, mail) == []
    number = emergency(table)
    assert request(table.team, number).officer_told_at is None
    assert tell(table, mail) == [Said(f"request {number}: the data-protection officer is told")]
    told_at = request(table.team, number).officer_told_at
    assert told_at is not None
    assert tell(table, mail) == []
    told(table.intake, number)
    assert request(table.team, number).officer_told_at == told_at
    (message,) = relay.taken
    assert (message["From"], message["To"]) == (SENDER, OFFICER)
    assert f"(demande n° {number})" in message["Subject"]
    assert message["Auto-Submitted"] == "auto-generated"
    text = "\n".join(message.get_content().splitlines())
    for said in (
        f"n° {number}\n",
        "URG-2026/3\n",
        ASKS,
        DECIDES,
        "désignées\N{NO-BREAK SPACE}: 2\n",
    ):
        assert said in text, text
    # A mailbox is no place for them.
    for kept_back in (table.first, table.second, "IPP1", "Exemple 1"):
        assert kept_back not in text


def test_nothing_opens_before_what_the_officer_is_told_is_written(table: Table) -> None:
    """The decision writes it: whoever opens identities cannot undo that."""
    number = emergency(table)
    with table.team.transaction(force_rollback=True):
        assert table.open(number) == ["IPP1", "IPP2"]
    assert [one.request for one in to_tell(table.intake)] == [number]


def test_an_emergency_that_was_refused_is_told_to_nobody(
    table: Table, relay: Relay, root: Root
) -> None:
    number = emergency(table, accepted=False)
    assert tell(table, relay.mail(root.path)) == []
    told(table.intake, number)
    assert request(table.team, number).officer_told_at is None


def test_the_register_cannot_say_the_officer_was_told_of_anything_else(table: Table) -> None:
    """Whoever writes in the table itself is held to it too."""
    told_now = "update correspondence.request set officer_told_at = %s where number = %s"
    number = emergency(table)
    table.decide(other := table.ask(table.first))
    waits = ask(
        table.team,
        table.keys,
        ASKS,
        Purpose.MEDICAL_EMERGENCY,
        "URG-2026/4",
        pseudonyms=[table.first],
    )
    now = datetime.now(UTC)
    for one, at in ((other, now), (waits, now), (number, now - timedelta(days=1))):
        with pytest.raises(errors.CheckViolation):
            table.owner.execute(told_now, [at, one])
    table.owner.execute(told_now, [now + timedelta(seconds=5), number])


def test_what_the_relay_did_not_take_is_sent_again(table: Table, relay: Relay, root: Root) -> None:
    """Even once the request is closed."""
    number = emergency(table)
    mail = relay.mail(root.path)
    relay.broken = True
    assert tell(table, mail) == [
        Said(
            f"request {number}: the data-protection officer is not told: "
            "the mail relay answered 451",
            failed=True,
        )
    ]
    assert request(table.team, number).officer_told_at is None
    table.later(timedelta(days=8))
    relay.broken = False
    assert [said.failed for said in tell(table, mail)] == [False]
    assert len(relay.taken) == 1


HUNG_UP = "the mail relay hung up, or did not answer in time"


@pytest.mark.parametrize(
    ("then", "why"),
    [
        ("refuse", "the mail relay answered 554"),
        ("close", "the mail relay answered 421"),
        ("hang up", HUNG_UP),
        ("say nothing", HUNG_UP),
    ],
)
def test_a_message_the_relay_will_not_take_keeps_no_other_waiting(
    table: Table, relay: Relay, root: Root, monkeypatch: pytest.MonkeyPatch, then: str, why: str
) -> None:
    """Whatever it does of that one, and at every run."""
    monkeypatch.setattr(officer, "TAKES_SECONDS", 1)
    before, wrong, after = (emergency(table, one) for one in ("URG-1", "URG-2", "URG-3"))
    relay.refuses, relay.then = "URG-2", then
    mail = relay.mail(root.path)
    assert [said.failed for said in tell(table, mail)] == [False, True, False]
    assert len(relay.taken) == 2
    (said,) = tell(table, mail)
    assert said.text == f"request {wrong}: the data-protection officer is not told: {why}"
    assert request(table.team, before).officer_told_at is not None
    assert request(table.team, after).officer_told_at is not None
    assert request(table.team, wrong).officer_told_at is None


def test_a_request_the_register_will_not_mark_keeps_no_other_waiting(
    table: Table, relay: Relay, root: Root
) -> None:
    wrong, after = emergency(table), emergency(table)
    table.owner.execute(
        f"alter table correspondence.request add constraint not_this "
        f"check (number <> {wrong} or officer_told_at is null)".encode()
    )
    refused, sent = tell(table, relay.mail(root.path))
    assert refused.failed
    assert refused.text.startswith(f"request {wrong}: the data-protection officer is not told: ")
    assert sent == Said(f"request {after}: the data-protection officer is told")
    assert len(relay.taken) == 1


def test_a_relay_that_is_gone_is_not_asked_for_each_message(table: Table, root: Root) -> None:
    emergency(table), emergency(table)
    relay = Relay(*root.sign(RELAY), Encryption.TLS)
    with _listening(relay):
        mail = relay.mail(root.path)
    (said,) = tell(table, mail)
    assert said == Said(
        "the data-protection officer is not told: "
        "the mail relay does not answer (ConnectionRefusedError)",
        failed=True,
    )


@pytest.mark.parametrize("word", ["MAIL", "QUIT"])
def test_only_a_message_is_given_the_time_to_be_looked_at(
    table: Table, relay: Relay, root: Root, monkeypatch: pytest.MonkeyPatch, word: str
) -> None:
    """A relay slow to say anything else would keep the next emergency waiting as long."""
    emergency(table)
    monkeypatch.setattr(officer, "RELAY_SECONDS", 0.5)
    monkeypatch.setattr(officer, "TAKES_SECONDS", 4)
    relay.dawdles[word] = 3
    started = time.monotonic()
    (said,) = tell(table, relay.mail(root.path))
    assert time.monotonic() - started < 2.5
    assert said.failed is (word == "MAIL")


def test_a_message_arrives_whole(relay: Relay, root: Root, shown: Certificate) -> None:
    """A line of one dot is how SMTP ends a message."""
    message = EmailMessage()
    message.set_content("avant\n.\n.point\n..deux\naprès\n", cte="quoted-printable")
    mail = relay.mail(root.path)
    with officer._connected(mail, trusting(mail, shown)) as held:
        officer._offer(held, mail)
        _give(held, message)
    (taken,) = relay.taken
    assert taken.get_content().splitlines() == ["avant", ".", ".point", "..deux", "après"]


def test_a_register_that_cannot_be_written_sends_nothing(
    table: Table, relay: Relay, root: Root
) -> None:
    """Or the officer would have the same message every minute."""
    emergency(table)
    table.owner.execute("alter role eds_pseudonymisation set default_transaction_read_only = on")
    try:
        with table.writes() as service:
            service.execute("set default_transaction_read_only = on")
            mail = relay.mail(root.path)
            (said,) = tell_officer(mail, SHOWN, lambda: service, lambda: SUMMER)
    finally:
        table.owner.execute("alter role eds_pseudonymisation reset default_transaction_read_only")
    assert said.failed
    assert relay.taken == []


def test_a_clock_put_back_since_the_decision_sends_one_message(
    table: Table, relay: Relay, root: Root
) -> None:
    number = emergency(table)
    table.owner.execute(
        "update correspondence.request set decided_at = now() + interval '5 minutes'"
    )
    mail = relay.mail(root.path)
    assert [said.failed for said in tell(table, mail)] == [False]
    assert tell(table, mail) == []
    one = request(table.team, number)
    assert one.officer_told_at == one.decided_at


def test_a_relay_has_time_to_look_at_a_message(
    table: Table, relay: Relay, root: Root, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It keeps what it was given: giving up before it answers would send it again."""
    emergency(table)
    monkeypatch.setattr(officer, "RELAY_SECONDS", 1)
    relay.thinks = 1.5
    assert [said.failed for said in tell(table, relay.mail(root.path))] == [False]
    assert len(relay.taken) == 1
    # And it has an end.
    emergency(table)
    monkeypatch.setattr(officer, "TAKES_SECONDS", 0.5)
    (said,) = tell(table, relay.mail(root.path))
    assert said.text.endswith(HUNG_UP)


def test_how_the_relay_takes_leave_changes_nothing(
    table: Table, relay: Relay, root: Root, monkeypatch: pytest.MonkeyPatch
) -> None:
    def leaves(_: smtplib.SMTP) -> None:
        raise smtplib.SMTPResponseException(421, b"closing")

    monkeypatch.setattr(smtplib.SMTP, "quit", leaves)
    emergency(table)
    assert [said.failed for said in tell(table, relay.mail(root.path))] == [False]


def test_a_relay_may_ask_who_writes(table: Table, root: Root, shown: Certificate) -> None:
    """The host shows the certificate of the platform's authority to one that wants it."""
    relay = Relay(*root.sign(RELAY), Encryption.TLS)
    relay.context.verify_mode = ssl.CERT_REQUIRED
    relay.context.load_verify_locations(shown.chain.parent / "root.crt")
    with _listening(relay):
        mail = relay.mail(root.path)
        check(mail, shown)
        emergency(table)
        assert [said.failed for said in tell(table, mail)] == [False]
        assert len(relay.taken) == 1


def test_the_relay_is_spoken_to_as_the_policy_says(root: Root, shown: Certificate) -> None:
    relay = Relay(*root.sign(RELAY), Encryption.TLS)
    relay.port = 465
    held = trusting(relay.mail(root.path), shown)
    assert held.minimum_version is ssl.TLSVersion.TLSv1_2
    assert held.verify_mode is ssl.CERT_REQUIRED
    assert held.check_hostname
    for one in held.get_ciphers():
        assert policy.suite_conforms(one["protocol"], one["name"]), one["name"]


def test_a_relay_with_old_encryption_is_said_so(root: Root) -> None:
    relay = Relay(*root.sign(RELAY), Encryption.STARTTLS)
    relay.context.maximum_version = ssl.TLSVersion.TLSv1_2
    relay.context.set_ciphers("AES128-SHA:@SECLEVEL=0")
    with _listening(relay):
        assert _refused(relay.mail(root.path)) == (
            "the mail relay and the platform agree on no encryption"
        )


def test_a_message_sent_twice_bears_one_identifier(table: Table, relay: Relay, root: Root) -> None:
    """The host stopped once the relay had taken it, and before that was kept."""
    emergency(table)
    mail = relay.mail(root.path)
    tell(table, mail)
    table.owner.execute("update correspondence.request set officer_told_at = null")
    tell(table, mail, SUMMER + timedelta(minutes=1))
    first, second = (message["Message-ID"] for message in relay.taken)
    assert first == second
    assert first.endswith("@example.org>")


def test_a_relay_that_would_take_it_is_sent_nothing(relay: Relay, root: Root) -> None:
    check(relay.mail(root.path), SHOWN)
    assert relay.taken == []


def _refused(mail: Mail) -> str:
    with pytest.raises(MailError) as error:
        check(mail, SHOWN)
    return str(error.value)


def test_a_relay_that_cannot_be_trusted_is_told_nothing(
    relay: Relay, root: Root, table: Table, tmp_path: Path
) -> None:
    """Neither one nobody vouches for, nor one that shows another's certificate."""
    number = emergency(table)
    for mail in (
        relay.mail(None),
        relay.mail(Root(tmp_path).path),
        relay.mail(root.path, host="127.0.0.1"),
    ):
        assert "the mail relay's certificate is refused" in _refused(mail)
        (said,) = tell(table, mail)
        assert said.failed
    assert relay.taken == []
    assert request(table.team, number).officer_told_at is None


def test_a_relay_that_refuses_the_officer_says_so_without_the_address(
    relay: Relay, root: Root
) -> None:
    why = _refused(relay.mail(root.path, officer=REFUSED))
    assert why == "the mail relay refuses the officer's address (550)"


def test_a_relay_that_refuses_the_platform_says_so(relay: Relay, root: Root) -> None:
    mail = relay.mail(root.path).model_copy(update={"sender": REFUSED})
    assert _refused(mail) == "the mail relay refuses the platform's address (550)"


@pytest.mark.parametrize("encryption", list(Encryption))
def test_a_relay_that_says_nothing_is_not_waited_for(
    root: Root, encryption: Encryption, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(officer, "RELAY_SECONDS", 0.2)
    relay = Relay(*root.sign(RELAY), encryption)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        relay.port = silent.getsockname()[1]

        def hangs_up() -> None:
            """Later, so that without that bound this test fails instead of waiting too."""
            caller, _ = silent.accept()
            with caller:
                given_up.wait(5)

        given_up = threading.Event()
        (answers := threading.Thread(target=hangs_up)).start()
        started = time.monotonic()
        why = _refused(relay.mail(root.path))
        lasted = time.monotonic() - started
        given_up.set()
        answers.join()
    assert why in (HUNG_UP, "the mail relay does not answer (TimeoutError)")
    assert lasted < 4


def test_a_relay_without_encryption_is_told_nothing(table: Table, root: Root) -> None:
    with _listening(Relay(*root.sign(RELAY), Encryption.STARTTLS), offers=False) as relay:
        mail = relay.mail(root.path)
        assert _refused(mail) == "the mail relay offers no encryption"
        emergency(table)
        assert [said.failed for said in tell(table, mail)] == [True]
        assert relay.taken == []


def test_a_certificate_that_cannot_be_read_is_not_the_relays_fault(
    relay: Relay, table: Table, tmp_path: Path
) -> None:
    emergency(table)
    why = "the relay's root or this host's certificate cannot be read"
    (tmp_path / "empty.pem").write_text("", encoding="utf-8")
    for missing in ("nowhere.pem", "empty.pem"):
        mail = relay.mail(tmp_path / missing)
        assert _refused(mail) == why
        (said,) = tell(table, mail)
        assert said == Said(f"the data-protection officer is not told: {why}", failed=True)


def test_a_relay_that_is_not_there_is_said_so(root: Root) -> None:
    gone = Relay(*root.sign(RELAY), Encryption.TLS)
    with _listening(gone):
        pass
    assert _refused(gone.mail(root.path)) == (
        "the mail relay does not answer (ConnectionRefusedError)"
    )


@pytest.mark.parametrize(
    "wrong",
    ["", "delegue", "a b@example.org", "a@example.org\nBcc: x@y", "<a@b>", "délégué@example.org"],
)
def test_a_mailbox_is_one_address(wrong: str) -> None:
    held = {
        "relay": {"host": RELAY, "port": 587},
        "encryption": "starttls",
        "sender": SENDER,
        "officer": OFFICER,
    }
    Mail.model_validate(held)
    for which in ("sender", "officer"):
        with pytest.raises(ValueError, match=which):
            Mail.model_validate(held | {which: wrong})


def test_a_reference_recorded_before_that_was_refused_stops_nothing(
    table: Table, relay: Relay, root: Root
) -> None:
    """Someone accepts or refuses it, and the officer is told, without the pseudonym."""
    held = "alter table correspondence.request {} trigger request_reference_names_nobody"
    table.owner.execute(held.format("disable").encode())
    refused = emergency(table, f"URG-{table.first.upper()}", accepted=False)
    accepted = emergency(table, f"URG-{table.first}/2")
    table.owner.execute(held.format("enable").encode())
    after = emergency(table)
    assert request(table.team, refused).accepted is False
    assert tell(table, relay.mail(root.path)) == [
        Said(f"request {number}: the data-protection officer is told")
        for number in (accepted, after)
    ]
    text = relay.taken[0].get_content()
    assert "URG-[...]/2" in text
    assert table.first not in text


def test_a_relay_has_a_name_and_a_database_may_have_an_address() -> None:
    """A certificate is checked against the first; a zone's host may only have the second."""
    address = {"host": "2001:db8::12", "port": 5432}
    assert Server.model_validate(address).host == "2001:db8::12"
    with pytest.raises(ValidationError):
        RelayServer.model_validate(address)


@pytest.mark.parametrize("around", ["{}", "URG-{}", "{}/2026"])
def test_a_reference_holds_no_pseudonym(table: Table, around: str) -> None:
    """The message says the reference as it was typed, and so do the register and the traces."""
    for pseudonym in (table.first, table.second.upper()):
        with pytest.raises(errors.CheckViolation, match="a reference holds no pseudonym"):
            emergency(table, around.format(pseudonym))
    emergency(table, "URG-0123456789abcdef")


def test_the_door_neither_reads_nor_says_what_the_officer_was_told(table: Table) -> None:
    number = emergency(table)
    with pytest.raises(errors.InsufficientPrivilege):
        to_tell(table.team)
    with pytest.raises(errors.InsufficientPrivilege):
        told(table.team, number)
