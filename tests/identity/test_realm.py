from __future__ import annotations

import copy
import io
import json
from typing import Any

import pytest

from eds.administration.administrators import CLIENT as ADMINISTRATORS_CLIENT
from eds.cli import CANNOT_RUN, OK, main
from eds.entitlements.profiles import platform_profiles
from eds.identity import policy
from eds.identity.realm import (
    BROWSER_FLOW,
    BROWSER_FORMS,
    CODE_FORM,
    DENY,
    NO_PASSWORD_GRANT,
    PASSWORD_FORM,
    REALM,
    SESSION_COOKIE,
    administrators_client,
    client_drift,
    realm,
    reidentification_client,
)
from eds.reidentification.address import CLIENT as REIDENTIFICATION_CLIENT

DOOR = "https://reidentification.example.org"
GIVEN = realm(platform_profiles(), DOOR)
CREATED: dict[str, Any] = GIVEN["create"]
FLOWS = {flow["alias"]: flow["authenticationExecutions"] for flow in CREATED["authenticationFlows"]}
# The deliberation's bounds, whatever the policy picks inside them.
MOST_FAILURES = 10


def steps(flow: str) -> list[tuple[str, str]]:
    return [
        (step.get("authenticator") or step["flowAlias"], step["requirement"])
        for step in sorted(FLOWS[flow], key=lambda step: step["priority"])
    ]


def test_a_session_takes_the_password_and_the_second_factor() -> None:
    assert CREATED["browserFlow"] == BROWSER_FLOW
    # A session goes on from its cookie, or opens through the forms: nothing else.
    assert steps(BROWSER_FLOW) == [(SESSION_COOKIE, "ALTERNATIVE"), (BROWSER_FORMS, "ALTERNATIVE")]
    # Both forms, for everyone: no condition on who has a second factor.
    assert steps(BROWSER_FORMS) == [(PASSWORD_FORM, "REQUIRED"), (CODE_FORM, "REQUIRED")]
    assert all(
        step["requirement"] != "CONDITIONAL" for executions in FLOWS.values() for step in executions
    )


def test_no_token_is_exchanged_for_a_password() -> None:
    assert CREATED["directGrantFlow"] == NO_PASSWORD_GRANT
    assert steps(NO_PASSWORD_GRANT) == [(DENY, "REQUIRED")]


def test_passwords_follow_the_policy() -> None:
    rules = CREATED["passwordPolicy"].split(" and ")
    # Eighty bits by the deliberation's example: fourteen characters of three kinds.
    assert policy.PASSWORD_LENGTH >= 14
    assert f"length({policy.PASSWORD_LENGTH})" in rules
    assert {"upperCase(1)", "lowerCase(1)", "digits(1)"} <= set(rules)
    # Commonly used passwords are refused from the product's list.
    assert f"passwordBlacklist({policy.DENYLIST_FILE})" in rules
    # No password is changed on a schedule for everyone; administrators renew separately.
    assert not any(rule.startswith("forceExpiredPasswordChange") for rule in rules)
    # The account closes for a time after a few failures in a row, and opens again by itself.
    assert CREATED["bruteForceProtected"] is True
    assert 0 < CREATED["failureFactor"] <= MOST_FAILURES
    assert CREATED["waitIncrementSeconds"] == CREATED["maxFailureWaitSeconds"] >= 60
    assert CREATED["permanentLockout"] is False


def test_nobody_makes_or_recovers_an_account_alone() -> None:
    assert CREATED["registrationAllowed"] is False
    assert CREATED["resetPasswordAllowed"] is False
    assert CREATED["rememberMe"] is False
    assert CREATED["sslRequired"] == "all"


def test_each_profile_is_a_group_of_the_realm() -> None:
    profiles = [profile.id for profile in platform_profiles().profiles]
    assert GIVEN["groups"] == profiles
    assert [group["name"] for group in CREATED["groups"]] == profiles


def test_deployment_keeps_every_setting_it_created() -> None:
    assert GIVEN["name"] == CREATED["realm"] == REALM
    assert GIVEN["settings"].items() <= CREATED.items()
    assert set(CREATED) - set(GIVEN["settings"]) == {"realm", "authenticationFlows", "groups"}


def test_identity_realm_prints_what_deployment_hands_over(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["identity", "realm", "--reidentification", DOOR]) == OK
    assert json.loads(capsys.readouterr().out) == GIVEN


@pytest.mark.parametrize("url", ["http://a.example.org", f"{DOOR}/", f"{DOOR}/*", "*", "https://*"])
def test_a_browser_is_sent_back_to_one_address_over_tls(
    url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["identity", "realm", "--reidentification", url]) == CANNOT_RUN
    assert capsys.readouterr().out == ""


CLIENT = administrators_client()
TEAM = reidentification_client(DOOR)


def test_people_sign_in_through_these_clients_and_no_other() -> None:
    assert GIVEN["clients"] == [CLIENT, TEAM]


def test_the_restricted_team_signs_in_as_administrators_do_and_back_at_its_door_alone() -> None:
    assert TEAM["clientId"] == REIDENTIFICATION_CLIENT
    assert TEAM["redirectUris"] == [f"{DOOR}/retour"]
    assert TEAM["attributes"]["post.logout.redirect.uris"] == f"{DOOR}/"
    own = {"clientId", "name", "redirectUris", "attributes"}
    assert {key: value for key, value in TEAM.items() if key not in own} == {
        key: value for key, value in CLIENT.items() if key not in own
    }
    assert CLIENT["attributes"].items() <= TEAM["attributes"].items()


def test_administrators_sign_in_through_a_client_that_holds_no_secret() -> None:
    assert CLIENT["clientId"] == ADMINISTRATORS_CLIENT
    assert CLIENT["publicClient"] is True
    # The person's own command proves it asked, with PKCE: nobody else can use the code.
    assert CLIENT["attributes"]["pkce.code.challenge.method"] == "S256"
    assert CLIENT["standardFlowEnabled"] is True


def test_that_client_gives_a_token_only_to_someone_who_signed_in_in_a_browser() -> None:
    assert CLIENT["directAccessGrantsEnabled"] is False
    assert CLIENT["implicitFlowEnabled"] is False
    assert CLIENT["serviceAccountsEnabled"] is False
    assert CLIENT["attributes"]["oauth2.device.authorization.grant.enabled"] == "false"
    assert CLIENT["attributes"]["oidc.ciba.grant.enabled"] == "false"
    assert CLIENT["attributes"]["use.refresh.tokens"] == "false"
    # Back to the person's own machine, on any port, and nowhere else.
    assert CLIENT["redirectUris"] == ["http://127.0.0.1/*"]
    assert CLIENT["webOrigins"] == []


def test_its_token_lives_a_minute_and_says_who_and_which_profiles_only() -> None:
    assert int(CLIENT["attributes"]["access.token.lifespan"]) <= 60
    assert CLIENT["fullScopeAllowed"] is False
    assert CLIENT["defaultClientScopes"] == ["basic"]
    assert CLIENT["optionalClientScopes"] == []
    claims = {mapper["config"]["claim.name"] for mapper in CLIENT["protocolMappers"]}
    assert claims == {"preferred_username", "groups"}
    for mapper in CLIENT["protocolMappers"]:
        assert mapper["config"]["id.token.claim"] == "true"
        assert mapper["config"]["access.token.claim"] == "false"
        assert mapper["config"]["userinfo.token.claim"] == "false"
    groups = next(mapper for mapper in CLIENT["protocolMappers"] if mapper["name"] == "groups")
    # Profiles by their own names, as the authority compares them.
    assert groups["config"]["full.path"] == "false"


def test_a_client_brought_back_to_its_definition_differs_in_nothing() -> None:
    held = copy.deepcopy(CLIENT)
    # What the provider adds of its own is left alone.
    held |= {"id": "a1b2", "surrogateAuthRequired": False, "nodeReRegistrationTimeout": -1}
    held["attributes"]["backchannel.logout.session.required"] = "true"
    held["protocolMappers"] = [
        mapper | {"id": "c3d4"} for mapper in reversed(CLIENT["protocolMappers"])
    ]
    assert client_drift(CLIENT, held) == []


def test_a_client_changed_by_hand_is_found() -> None:
    held = copy.deepcopy(CLIENT)
    held["directAccessGrantsEnabled"] = True
    held["attributes"]["pkce.code.challenge.method"] = "plain"
    held["redirectUris"] = ["http://127.0.0.1/*", "https://attacker.invalid/*"]
    held["defaultClientScopes"] = ["basic", "email"]
    held["protocolMappers"][1]["config"]["full.path"] = "true"
    assert client_drift(CLIENT, held) == [
        "directAccessGrantsEnabled",
        "redirectUris",
        "attributes.pkce.code.challenge.method",
        "defaultClientScopes",
        f"protocolMappers.{CLIENT['protocolMappers'][1]['name']}",
    ]
    held = copy.deepcopy(CLIENT)
    held["protocolMappers"].append(
        {"name": "email", "protocolMapper": "oidc-usermodel-property-mapper"}
    )
    assert client_drift(CLIENT, held) == ["protocolMappers"]
    assert "clientId" in client_drift(CLIENT, {})


def test_the_command_compares_what_the_provider_holds(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for changed, drift in (({"id": "a1b2"}, []), ({"publicClient": False}, ["publicClient"])):
        asked = json.dumps({"wanted": TEAM, "held": TEAM | changed})
        monkeypatch.setattr("sys.stdin", io.StringIO(asked))
        assert main(["identity", "client-drift"]) == OK
        assert json.loads(capsys.readouterr().out) == drift
    for asked in ("not json", "[]", json.dumps(TEAM), json.dumps({"wanted": TEAM, "held": None})):
        monkeypatch.setattr("sys.stdin", io.StringIO(asked))
        assert main(["identity", "client-drift"]) == CANNOT_RUN
