"""The realm the identity provider is given: who signs in, and how.

One realm for everyone the platform lets in. A session opens with a password
and a code from an authenticator application, never with the password alone:
someone who has no authenticator yet is made to add one before anything opens,
and no token is ever exchanged for a password. Each entitlement profile is a
group of the realm.

The representation is Keycloak's. Deployment creates the realm from `create`,
keeps `settings` as they are here at every run, and adds the missing `groups`.
It also keeps the realm's clients for people as they are defined here: the one
through which administrators get their SSH certificates, and the one the
restricted team signs in through to look identities up. A client that differs
is made again.
"""

from __future__ import annotations

import json
from typing import Any

from eds.administration.administrators import CLIENT as ADMINISTRATORS_CLIENT
from eds.entitlements.profiles import Profiles
from eds.identity import policy
from eds.identity.accounts import IDENTITY_MANAGER, MANAGER_ROLES, privileged_groups
from eds.reidentification.address import BACK
from eds.reidentification.address import CLIENT as REIDENTIFICATION_CLIENT

REALM = "eds-blueprint"
BROWSER_FLOW = "eds-blueprint browser"
BROWSER_FORMS = "eds-blueprint browser forms"
NO_PASSWORD_GRANT = "eds-blueprint no password grant"  # noqa: S105 - the name of a flow

PASSWORD_FORM = "auth-username-password-form"  # noqa: S105 - the name of a form
CODE_FORM = "auth-otp-form"
SESSION_COOKIE = "auth-cookie"
DENY = "deny-access-authenticator"


def _step(
    requirement: str, priority: int, *, authenticator: str | None = None, flow: str | None = None
) -> dict[str, Any]:
    step: dict[str, Any] = {
        "requirement": requirement,
        "priority": priority,
        "authenticatorFlow": flow is not None,
        "userSetupAllowed": False,
    }
    if flow is None:
        step["authenticator"] = authenticator
    else:
        step["flowAlias"] = flow
    return step


def _flow(
    alias: str, description: str, steps: list[dict[str, Any]], *, top: bool
) -> dict[str, Any]:
    return {
        "alias": alias,
        "description": description,
        "providerId": "basic-flow",
        "topLevel": top,
        "builtIn": False,
        "authenticationExecutions": steps,
    }


def flows() -> list[dict[str, Any]]:
    return [
        _flow(
            BROWSER_FLOW,
            "A session opens with a password and a second factor, or goes on from one that did",
            [
                _step("ALTERNATIVE", 10, authenticator=SESSION_COOKIE),
                _step("ALTERNATIVE", 20, flow=BROWSER_FORMS),
            ],
            top=True,
        ),
        _flow(
            BROWSER_FORMS,
            "The password, then the second factor: both, for everyone",
            [
                _step("REQUIRED", 10, authenticator=PASSWORD_FORM),
                _step("REQUIRED", 20, authenticator=CODE_FORM),
            ],
            top=False,
        ),
        _flow(
            NO_PASSWORD_GRANT,
            "No token is exchanged for a password",
            [_step("REQUIRED", 10, authenticator=DENY)],
            top=True,
        ),
    ]


def password_policy() -> str:
    return " and ".join(
        (
            f"length({policy.PASSWORD_LENGTH})",
            "upperCase(1)",
            "lowerCase(1)",
            "digits(1)",
            "notUsername(undefined)",
            "notEmail(undefined)",
            f"passwordBlacklist({policy.DENYLIST_FILE})",
        )
    )


def settings() -> dict[str, Any]:
    """What deployment keeps as it is here, whatever was changed by hand since."""
    return {
        "enabled": True,
        "displayName": "EDS Blueprint",
        "sslRequired": "all",
        "registrationAllowed": False,
        "resetPasswordAllowed": False,
        "rememberMe": False,
        "editUsernameAllowed": False,
        "loginWithEmailAllowed": False,
        "verifyEmail": False,
        "internationalizationEnabled": True,
        "supportedLocales": ["en", "fr"],
        "defaultLocale": "fr",
        "passwordPolicy": password_policy(),
        "bruteForceProtected": True,
        "permanentLockout": False,
        "failureFactor": policy.FAILURES_BEFORE_CLOSING,
        "waitIncrementSeconds": policy.CLOSED_SECONDS,
        "maxFailureWaitSeconds": policy.CLOSED_SECONDS,
        "maxDeltaTimeSeconds": policy.FAILURES_FORGOTTEN_SECONDS,
        "otpPolicyType": "totp",
        "otpPolicyAlgorithm": policy.CODE_DIGEST,
        "otpPolicyDigits": policy.CODE_DIGITS,
        "otpPolicyPeriod": policy.CODE_SECONDS,
        "otpPolicyLookAheadWindow": 1,
        "otpPolicyCodeReusable": False,
        # Events go to the server's journal, hence to the trace store, not to its database.
        "eventsEnabled": False,
        "eventsListeners": ["jboss-logging"],
        "adminEventsEnabled": False,
        "browserFlow": BROWSER_FLOW,
        "directGrantFlow": NO_PASSWORD_GRANT,
    }


# How long a token lives: it is used the moment it is given.
TOKEN_SECONDS = 60
# Where the administrator's own command waits for the browser: any port of the loopback.
LOOPBACK = "http://127.0.0.1/*"
# Claims that never reach the authority's journal: the token carries only who
# signed in, their profiles and the provider's own claims (subject, time of sign-in).
CLIENT_SCOPES = ["basic"]


def _claim(name: str, mapper: str, **config: str) -> dict[str, Any]:
    return {
        "name": name,
        "protocol": "openid-connect",
        "protocolMapper": mapper,
        "config": {
            "claim.name": name,
            "id.token.claim": "true",
            "access.token.claim": "false",
            "userinfo.token.claim": "false",
            "introspection.token.claim": "false",
            **config,
        },
    }


def _client(id_: str, name: str, back: str, **attributes: str) -> dict[str, Any]:
    """A client people sign in through, in their browser and no other way.

    It holds no secret, and proves with PKCE that it asked. No password is
    exchanged for a token, and no device signs in on a person's behalf.
    """
    return {
        "clientId": id_,
        "name": name,
        "enabled": True,
        "protocol": "openid-connect",
        "publicClient": True,
        "standardFlowEnabled": True,
        "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "serviceAccountsEnabled": False,
        "consentRequired": False,
        "fullScopeAllowed": False,
        "frontchannelLogout": False,
        "redirectUris": [back],
        "webOrigins": [],
        "attributes": {
            "pkce.code.challenge.method": "S256",
            "oauth2.device.authorization.grant.enabled": "false",
            "oidc.ciba.grant.enabled": "false",
            "use.refresh.tokens": "false",
            "access.token.lifespan": str(TOKEN_SECONDS),
            **attributes,
        },
        "defaultClientScopes": CLIENT_SCOPES,
        "optionalClientScopes": [],
        "protocolMappers": [
            _claim(
                "preferred_username",
                "oidc-usermodel-attribute-mapper",
                **{"user.attribute": "username", "jsonType.label": "String"},
            ),
            _claim("groups", "oidc-group-membership-mapper", **{"full.path": "false"}),
        ],
    }


def administrators_client() -> dict[str, Any]:
    """The client administrators sign in through, to have the authority sign their SSH key.

    The administrator's own command opens the browser and waits on the
    loopback. The only token it gets is shown to the authority at once.
    """
    return _client(ADMINISTRATORS_CLIENT, "SSH certificates of the administrators", LOOPBACK)


def reidentification_client(url: str) -> dict[str, Any]:
    """The client the restricted team signs in through, at its door's own address (ADR 30).

    The provider sends a browser back there and nowhere else, with the answer
    to a question that door alone can use.
    """
    return _client(
        REIDENTIFICATION_CLIENT,
        "Identities looked up by the restricted team",
        f"{url}{BACK}",
        **{"post.logout.redirect.uris": f"{url}/"},
    )


def client_drift(wanted: dict[str, Any], held: dict[str, Any]) -> list[str]:
    """What the provider holds of a client that differs from its definition; empty if nothing.

    Only what the definition says is compared: the provider adds settings of
    its own, which are left alone.
    """
    drift = []
    for key, value in wanted.items():
        if key == "attributes":
            attributes = held.get(key) or {}
            drift += [
                f"attributes.{name}"
                for name, wanted_value in value.items()
                if attributes.get(name) != wanted_value
            ]
        elif key == "protocolMappers":
            mappers = {mapper.get("name"): mapper for mapper in held.get(key) or []}
            if set(mappers) != {mapper["name"] for mapper in value}:
                drift.append(key)
                continue
            for mapper in value:
                found = mappers[mapper["name"]]
                config = found.get("config") or {}
                if found.get("protocolMapper") != mapper["protocolMapper"] or any(
                    config.get(name) != setting for name, setting in mapper["config"].items()
                ):
                    drift.append(f"{key}.{mapper['name']}")
        elif isinstance(value, list):
            if sorted(held.get(key) or []) != sorted(value):
                drift.append(key)
        elif held.get(key) != value:
            drift.append(key)
    return drift


def groups(profiles: Profiles) -> list[str]:
    return [profile.id for profile in profiles.profiles]


def realm(profiles: Profiles, reidentification: str) -> dict[str, Any]:
    """What deployment hands the identity provider.

    `reidentification` is the address of the restricted team's door.
    """
    names = groups(profiles)
    create = {
        "realm": REALM,
        **settings(),
        "authenticationFlows": flows(),
        "groups": [{"name": name} for name in names],
    }
    return {
        "name": REALM,
        "create": create,
        "settings": settings(),
        "groups": names,
        "identity_manager": IDENTITY_MANAGER,
        "manager_roles": sorted(MANAGER_ROLES),
        "privileged_groups": sorted(privileged_groups(profiles)),
        "administrator_password_days": policy.ADMINISTRATOR_PASSWORD_DAYS,
        "common_passwords_file": policy.DENYLIST_FILE,
        "clients": [administrators_client(), reidentification_client(reidentification)],
    }


def render_realm(profiles: Profiles, reidentification: str) -> str:
    return (
        json.dumps(realm(profiles, reidentification), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n"
    )
