"""How a person proves who they are: a password, then a second factor.

The password rules are the CNIL's recommendation in force, its deliberation
2022-100 of 21 July 2022, which replaced 2017-012. It asks more of a password
the less stands beside it: 80 bits of entropy when the password stands alone,
50 when access to the account is also restricted after failures. The platform
takes the first figure although every session also takes a second factor, by
the deliberation's own example (fourteen characters with upper case, lower
case and digits), and restricts access as the second case describes: an
account closes for a time after at most ten failures in a row.

The deliberation no longer wants passwords changed on a schedule, except for
privileged accounts: those are renewed after a year, and nobody else is made
to change on a schedule. Secrets known to be commonly used are refused from
a list the product ships (`DENYLIST_FILE`).
"""

from __future__ import annotations

PASSWORD_LENGTH = 14
# Failures in a row before the account closes; the deliberation allows ten.
FAILURES_BEFORE_CLOSING = 5
CLOSED_SECONDS = 15 * 60
# Failures stop counting as "in a row" after this long without one.
FAILURES_FORGOTTEN_SECONDS = 12 * 60 * 60

# How often an administration account's password must be renewed (§54).
ADMINISTRATOR_PASSWORD_DAYS = 365
# File name under the provider's password-blacklists directory (ADR 13).
# Named without "password" so static analysis does not take the constant for a
# credential: its value is a shipped denylist filename, never a secret.
DENYLIST_FILE = "eds-blueprint.txt"

# The second factor is a code from an authenticator application, with the
# parameters every such application implements (RFC 6238's defaults).
CODE_DIGITS = 6
CODE_SECONDS = 30
CODE_DIGEST = "HmacSHA1"
