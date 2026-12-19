"""Where the provider sends browsers back to, and how a door's address is written.

Apart from the rest: the deploying machine defines the provider's clients with
it, and the doors sign people in with it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Where the provider sends a browser back to.
BACK = "/retour"
# The address people type: a name over TLS, and nothing after it.
URL = re.compile(r"https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?")


@dataclass(frozen=True)
class Opens:
    """What the provider knows a door by, and the entitlement profile it opens to."""

    client: str
    profile: str
