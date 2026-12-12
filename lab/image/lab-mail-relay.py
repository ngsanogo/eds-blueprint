"""The hospital's mail relay, as the lab has it: takes mail for one mailbox, under TLS.

Stands in for what the hospital already runs. A message goes to a folder that
the deployment proofs read; nothing leaves the machine.
"""

import asyncio
import ssl
from mailbox import Maildir

from aiosmtpd.smtp import SMTP

OFFICER = "delegue@hospital.test"
# The hospital's authority signed one certificate for the machine (`lab-directory-setup`).
TLS = "/etc/ldap/tls/directory"
FOLDER = "/srv/mail"


class Relay:
    def __init__(self) -> None:
        self.folder = Maildir(FOLDER)

    async def handle_RCPT(self, _server, _session, envelope, address, _options):  # noqa: N802 - the library's name
        if address != OFFICER:
            return "550 5.1.1 no such mailbox"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, _server, _session, envelope):  # noqa: N802 - the library's name
        self.folder.add(envelope.content)
        return "250 OK"


context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.minimum_version = ssl.TLSVersion.TLSv1_2
context.load_cert_chain(f"{TLS}.crt", f"{TLS}.key")


async def serve() -> None:
    loop = asyncio.get_running_loop()
    relay = Relay()

    def session() -> SMTP:
        return SMTP(relay, hostname="site", tls_context=context, require_starttls=True, loop=loop)

    server = await loop.create_server(session, "0.0.0.0", 587)  # noqa: S104 - the lab's own network
    await server.serve_forever()


asyncio.run(serve())
