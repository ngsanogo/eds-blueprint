"""How the identity provider knows the restricted team's door.

Apart from the rest: the deploying machine defines the provider's client with
it, and the door signs people in with it.
"""

from __future__ import annotations

import re

CLIENT = "eds-blueprint-reidentification"
# Where the provider sends a browser back to.
BACK = "/retour"
# The address the team types: a name over TLS, and nothing after it.
URL = re.compile(r"https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?")
