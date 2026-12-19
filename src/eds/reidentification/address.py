"""How the identity provider knows the restricted team's door, and whom it opens to."""

from __future__ import annotations

from eds.door.address import Opens

# The provider's client, and the entitlement profile the door opens to.
OPENS = Opens(client="eds-blueprint-reidentification", profile="reidentification")
