"""Tells the hospital's data-protection officer, by mail, of each medical emergency.

An emergency opens identities like any other request, once two people saw it.
The officer is told of it within minutes, by the hospital's own mail relay.
The message says who asked, who accepted, under which reference and how many
people it is about. The platform adds neither an identity nor a pseudonym: a
mailbox is no place for them.

The nominative zone keeps what is left to say (`0008_officer.sql`). A message
the relay did not take is sent again at the next run, and keeps none of the
others waiting. It may come twice, under the same identifier, when the register
could not be kept once the relay had taken it: the host stopped, or the
database went away.
"""

from __future__ import annotations

import re
import smtplib
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

from psycopg import Connection, Error
from pydantic import Field

from eds.compliance.model import Model
from eds.intake.service import what_failed
from eds.intake.settings import Server
from eds.intake.transit import Said
from eds.nominative.requests import ToTell, to_tell, told
from eds.reidentification.texts import texts

PARIS = ZoneInfo("Europe/Paris")
# How long the relay may take to answer each thing it is told, and then to take
# a message: it may look for viruses before it answers (RFC 5321, 4.5.3.2.6).
# Given up on sooner, it would keep the message and be sent it again.
RELAY_SECONDS = 30
TAKES_SECONDS = 600
# An address that any relay takes: no name, no quotes, and no letter outside ASCII.
MAILBOX = r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$"
# What TLS 1.2 may use; `eds.pki.policy` is what the tests hold it to.
SUITES = "ECDHE+AESGCM:ECDHE+CHACHA20"


class Certificate(NamedTuple):
    """What the host shows a relay that asks who it is."""

    chain: Path
    key: Path


class Encryption(StrEnum):
    """How the relay is spoken to: never without TLS."""

    # From the first byte, or once the relay was asked for it.
    TLS = "tls"
    STARTTLS = "starttls"


class RelayServer(Server):
    """Known by its name, which its certificate bears."""

    host: str = Field(pattern=r"^[A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$")


class Mail(Model):
    """The hospital's mail relay, and who writes to whom."""

    relay: RelayServer
    encryption: Encryption
    # The root of the authority that signed the relay's certificate; none when
    # it is one that Debian trusts.
    root: Path | None = None
    sender: str = Field(pattern=MAILBOX)
    officer: str = Field(pattern=MAILBOX)


class MailError(Exception):
    """The relay took nothing; the message says why, and quotes neither an address nor a text."""


def _why(error: Exception) -> str:
    match error:
        case smtplib.SMTPRecipientsRefused(recipients=refused):
            codes = sorted({str(code) for code, _ in refused.values()})
            return f"the mail relay refuses the officer's address ({', '.join(codes)})"
        case smtplib.SMTPSenderRefused(smtp_code=code):
            return f"the mail relay refuses the platform's address ({code})"
        case smtplib.SMTPNotSupportedError():
            return "the mail relay offers no encryption"
        case smtplib.SMTPResponseException(smtp_code=code):
            return f"the mail relay answered {code}"
        case smtplib.SMTPServerDisconnected():
            return "the mail relay hung up, or did not answer in time"
        case ssl.SSLCertVerificationError(verify_message=why):
            return f"the mail relay's certificate is refused: {why}"
        case ssl.SSLError():
            return "the mail relay and the platform agree on no encryption"
        case _:
            return f"the mail relay does not answer ({type(error).__name__})"


def trusting(mail: Mail, shown: Certificate) -> ssl.SSLContext:
    """What the relay is spoken to with; it may ask for the host's certificate."""
    try:
        context = ssl.create_default_context(cafile=str(mail.root) if mail.root else None)
        context.load_cert_chain(shown.chain, shown.key)
    except OSError:
        raise MailError("the relay's root or this host's certificate cannot be read") from None
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers(SUITES)
    return context


def _encrypted(mail: Mail, context: ssl.SSLContext) -> smtplib.SMTP:
    """The relay, once nobody else can read what it is told."""
    host, port = mail.relay.host, mail.relay.port
    if mail.encryption is Encryption.TLS:
        return smtplib.SMTP_SSL(host, port, timeout=RELAY_SECONDS, context=context)
    relay = smtplib.SMTP(host, port, timeout=RELAY_SECONDS)  # NOSONAR - encrypted just below
    try:
        relay.starttls(context=context)
    except BaseException:
        relay.close()
        raise
    return relay


@contextmanager
def _connected(mail: Mail, context: ssl.SSLContext) -> Iterator[smtplib.SMTP]:
    relay = _encrypted(mail, context)
    try:
        yield relay
        # What was said is said: how the relay takes leave changes nothing.
        with suppress(OSError, smtplib.SMTPException):
            relay.quit()
    finally:
        relay.close()


def _offer(relay: smtplib.SMTP, mail: Mail) -> None:
    """Says who writes to whom."""
    relay.ehlo_or_helo_if_needed()
    code, _ = relay.mail(mail.sender)
    if code != 250:
        raise smtplib.SMTPSenderRefused(code, b"", mail.sender)
    code, _ = relay.rcpt(mail.officer)
    if code not in (250, 251):
        raise smtplib.SMTPRecipientsRefused({mail.officer: (code, b"")})


def _give(relay: smtplib.SMTP, message: EmailMessage) -> None:
    """Hands a message over, and leaves the relay the time to look at it, and no other time."""
    code, _ = relay.docmd("data")
    if code != 354:
        raise smtplib.SMTPDataError(code, b"")
    # A line that begins with a dot would end the message: it is given two (RFC 5321, 4.5.2).
    relay.send(re.sub(rb"(?m)^\.", b"..", message.as_bytes(policy=SMTP)) + b".\r\n")
    assert relay.sock is not None  # noqa: S101 - what was just written to
    relay.sock.settimeout(TAKES_SECONDS)
    code, _ = relay.getreply()
    relay.sock.settimeout(RELAY_SECONDS)
    if code != 250:
        raise smtplib.SMTPDataError(code, b"")


def check(mail: Mail, shown: Certificate) -> None:
    """Asks the relay whether it would take a message to the officer, and sends none."""
    context = trusting(mail, shown)
    try:
        with _connected(mail, context) as relay:
            _offer(relay, mail)
            relay.rset()
    except (OSError, smtplib.SMTPException) as error:
        raise MailError(_why(error)) from None


def _moment(at: datetime) -> str:
    return f"{at.astimezone(PARIS):%d/%m/%Y à %H:%M}"


def written(mail: Mail, one: ToTell, now: datetime) -> EmailMessage:
    """What the officer reads of a request."""
    held = texts().officer
    message = EmailMessage()
    message["From"] = mail.sender
    message["To"] = mail.officer
    message["Subject"] = held.subject.format(number=one.request)
    message["Date"] = format_datetime(now)
    # The same each time it is sent.
    domain = mail.sender.rpartition("@")[2]
    decided = int(one.decided_at.timestamp())
    message["Message-ID"] = f"<request-{one.request}.{decided}@{domain}>"
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(
        held.text.format(
            number=one.request,
            reference=one.reference,
            people=one.people,
            recorded_by=one.recorded_by,
            recorded_at=_moment(one.recorded_at),
            decided_by=one.decided_by,
            decided_at=_moment(one.decided_at),
            open_until=_moment(one.open_until),
        )
    )
    return message


def _tell(
    nominative: Connection, relay: smtplib.SMTP, mail: Mail, one: ToTell, now: datetime
) -> str | None:
    """Sends one message; says why, when it is not sent.

    The register says it is gone first, and keeps that once the relay took
    it. In the other order, a register that cannot be written would have the
    same message sent again every minute.
    """
    try:
        with nominative.transaction():
            told(nominative, one.request)
            _offer(relay, mail)
            _give(relay, written(mail, one, now))
    except (OSError, smtplib.SMTPException) as error:
        return _why(error)
    except Error as error:
        if nominative.closed:
            raise
        return what_failed(error)
    return None


def tell_officer(
    mail: Mail,
    shown: Certificate,
    connect: Callable[[], Connection],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Iterator[Said]:
    """Sends what is left to say, one message for each request, whatever became of the others."""
    try:
        with connect() as nominative:
            waiting = to_tell(nominative)
            if not waiting:
                return
            context = trusting(mail, shown)
            for one in waiting:
                # A connection each: one the relay hangs up on takes no other with it.
                with _connected(mail, context) as relay:
                    why = _tell(nominative, relay, mail, one, clock())
                said = f"request {one.request}: the data-protection officer is"
                yield Said(f"{said} not told: {why}", failed=True) if why else Said(f"{said} told")
    except MailError as error:
        yield Said(f"the data-protection officer is not told: {error}", failed=True)
    except (OSError, smtplib.SMTPException) as error:
        yield Said(f"the data-protection officer is not told: {_why(error)}", failed=True)
    except Error as error:
        yield Said(f"the data-protection officer is not told: {what_failed(error)}", failed=True)
