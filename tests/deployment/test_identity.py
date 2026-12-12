"""Deployment proofs of how people sign in (SEC-AUT-1.1, SEC-AUT-1.2).

They read what the identity provider did with two made-up people the
observation gave it for the time of a trial: one with a password and an
authenticator application, one with a password alone.
"""

from __future__ import annotations

import ssl
import urllib.error
from datetime import UTC, datetime
from typing import Any

import pytest

from eds.compliance.model import Export
from eds.entitlements.profiles import platform_profiles
from eds.identity.accounts import MANAGER_ROLES
from eds.identity.realm import settings
from eds.identity.report import entropy, render_sign_in_report
from tests.deployment import observe
from tests.deployment.observing import EXAMPLE_PASSWORD, PASSWORDS, Site

RUNNING = {"enabled": "enabled", "active": "active"}
# The entropy the recommendation asks of a password used alone, in bits.
ALONE_BITS = 80
# The most failures in a row after which the recommendation has an account closed.
MOST_FAILURES = 10
# The recommendation wants a delay after five failures to last longer than this, in seconds.
LONGER_THAN = 60
# Functions made to keep passwords, with a cost in time and memory.
MADE_FOR_PASSWORDS = frozenset({"argon2"})
# The shortest salt the recommendation asks for, in bits.
SHORTEST_SALT = 128


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def test_a_connection_cut_before_anything_was_asked_is_opened_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three times at most; and nothing else that goes wrong is asked again."""
    monkeypatch.setattr(observe, "PAUSE_SECONDS", 0)
    cut = urllib.error.URLError(ssl.SSLEOFError(8, "cut"))
    distrusted = urllib.error.URLError(ssl.SSLCertVerificationError(1, "not this authority's"))
    answered = observe.Answer(200, "", "")
    type Turn = observe.Answer | urllib.error.URLError
    trials: list[tuple[list[Turn], Turn, int]] = [
        ([cut, cut, answered], answered, 3),
        ([cut, cut, cut, answered], cut, 3),
        ([distrusted, answered], distrusted, 1),
    ]
    for said, outcome, asked in trials:
        left = list(said)

        def answer(_: object, left: list[Turn] = left) -> observe.Answer:
            turn = left.pop(0)
            if isinstance(turn, Exception):
                raise turn
            return turn

        caller = observe.Caller(ssl.create_default_context())
        monkeypatch.setattr(caller, "_answer", answer)
        if outcome is answered:
            assert caller.send("GET", "https://svc.test/") == answered
        else:
            with pytest.raises(urllib.error.URLError) as raised:
                caller.send("GET", "https://svc.test/")
            assert raised.value is outcome
        assert len(said) - len(left) == asked


def _bits(shape: dict[str, Any]) -> float:
    return entropy(shape["length"], shape["kinds"])


def _provider(site: Site) -> tuple[str, dict[str, Any]]:
    """The site's identity provider and its host; fails when it could not be questioned."""
    providers = {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].identity) is not None
    }
    if len(providers) != 1:
        pytest.fail(f"the site has {len(providers)} identity providers, not one", pytrace=False)
    ((host, provider),) = providers.items()
    problems = []
    if {name: provider["service"].get(name) for name in RUNNING} != RUNNING:
        problems.append(f"{host}: the identity provider is not running, or not at boot")
    if "error" in provider:
        problems.append(
            f"{host}: the identity provider could not be questioned: {provider['error']}"
        )
    elif not provider["administered"]:
        problems.append(f"{host}: the identity provider refuses the deployment key")
    _none(problems)
    return host, provider


def _trial(site: Site) -> tuple[str, dict[str, Any]]:
    """What the provider did with the made-up people; fails when the trial did not happen.

    A trial proves nothing unless it can see a session open: the person who
    gives the password and the right code must get one.
    """
    host, provider = _provider(site)
    trial: dict[str, Any] = provider["trial"]
    problems = []
    if not trial["made"]:
        problems.append(f"{host}: the trial's people could not be made ({trial['refused']})")
    elif not trial["right_code"]["opened"]:
        problems.append(
            f"{host}: the password and the right code open no session: the trial shows nothing"
        )
    if trial["left_behind"]:
        problems.append(f"{host}: the trial left {', '.join(trial['left_behind'])} behind")
    _none(problems)
    return host, trial


def test_no_session_opens_without_a_second_factor(
    site: Site, evidence_reports: dict[Export, str]
) -> None:
    """A password alone opens nothing: the provider asks for a code, and only the right one does.

    Tried with a person who has an authenticator application: after the
    password the provider asks for the code, and no session is open, not even
    for the same browser asking again; a wrong code changes nothing. Tried with
    a person who has none: the provider makes them add one before anything opens.
    Nobody signs in beside that realm: the one the provider is administered
    through holds no person.
    """
    host, trial = _trial(site)
    _, provider = _provider(site)
    evidence_reports[Export.SIGN_IN_TRIAL] = render_sign_in_report(
        host,
        trial,
        provider["realm"]["settings"],
        observed_at=datetime.now(UTC),
        directory=site.directory.reported(),
    )
    problems = [
        f"{host}: `{person}` administers the identity provider from outside the realm"
        for person in provider["administration"]["people"]
    ]
    for step, wanted, said in (
        ("password_alone", "code", "after the password alone"),
        ("wrong_code", "code", "after a wrong code"),
        ("without_second_factor", "enrolment", "for a person who has no second factor"),
    ):
        seen = trial[step]
        if seen["opened"]:
            problems.append(f"{host}: a session is open {said}")
        if seen["asked"] != wanted:
            problems.append(f"{host}: {said}, the provider asks for {seen['asked']}, not {wanted}")
    _none(problems)


def test_no_token_is_exchanged_for_a_password(site: Site) -> None:
    """A client that hands over a person's password gets no token, with the right code or without.

    The trial's client is allowed everything a client can ask for, and it
    hands over a password that opens a session through the forms.
    """
    host, trial = _trial(site)
    problems = []
    for step, said in (
        ("password_grant", "a password and the right code"),
        ("grant_without_second_factor", "a password"),
    ):
        if trial[step]["token"]:
            problems.append(f"{host}: a token is granted to a client that hands over {said}")
        elif not 400 <= trial[step]["status"] < 500:
            problems.append(
                f"{host}: handing over {said} ends in status {trial[step]['status']}, not a refusal"
            )
    _none(problems)


def test_passwords_follow_the_policy(site: Site) -> None:
    """The provider refuses a password weaker than the recommendation asks, and closes on failures.

    Tried: the recommendation's example of a password used alone is taken, and
    every password tried under its eighty bits is refused. An account closes
    after a few failures in a row, within the ten the recommendation allows,
    and then refuses the right password; it stays closed longer than a minute
    and opens again by itself.
    """
    host, trial = _trial(site)
    _, provider = _provider(site)
    held = provider["realm"]["settings"]
    problems = []
    weaker = [shape for shape in PASSWORDS if _bits(shape) < ALONE_BITS]
    assert weaker, "no password under the recommendation is tried"
    assert _bits(EXAMPLE_PASSWORD) >= ALONE_BITS
    for tried in trial["passwords"]:
        shape = tried["shape"]
        said = f"a password of {shape['length']} characters ({', '.join(shape['kinds'])})"
        if tried["taken"] is None:
            problems.append(f"{host}: {said} could not be tried")
        elif tried["taken"] and shape in weaker:
            problems.append(f"{host}: {said} is taken, with {_bits(shape):.1f} bits of entropy")
        elif not tried["taken"] and shape == EXAMPLE_PASSWORD:
            problems.append(f"{host}: {said}, the recommendation's own example, is refused")
    if len(trial["passwords"]) != len(PASSWORDS):
        problems.append(f"{host}: {len(trial['passwords'])} passwords were tried, not all")

    closing = trial["closing"]
    failures = len(closing["closed"])
    if failures > MOST_FAILURES or not closing["closed"][-1]:
        problems.append(f"{host}: an account is still open after {failures} failures in a row")
    if any(closing["closed"][:-1]):
        problems.append(
            f"{host}: an account closes after {closing['closed'].index(True) + 1} failures, "
            f"before the {failures} the product sets"
        )
    if closing["then"]["opened"] or closing["then"]["asked"] != "password":
        problems.append(f"{host}: a closed account still takes the right password")
    if held["permanentLockout"] is not False:
        problems.append(f"{host}: a closed account stays closed until someone opens it")
    if held["waitIncrementSeconds"] <= LONGER_THAN:
        problems.append(f"{host}: a closed account opens again within a minute")
    _none(problems)


def test_a_password_is_kept_only_as_its_salted_hash(site: Site) -> None:
    """The provider keeps of a password what a function made for passwords gives, with a salt.

    Read in the provider's database for the trial's person: the function, the
    length of the salt, and that the password itself is nowhere in what is kept.
    """
    host, trial = _trial(site)
    stored = trial["stored"]
    if stored is None:
        pytest.fail(f"{host}: what the provider keeps of a password could not be read")
    problems = []
    if stored["in_clear"]:
        problems.append(f"{host}: the provider keeps a password as it was typed")
    if stored["function"] not in MADE_FOR_PASSWORDS:
        problems.append(
            f"{host}: a password is kept with `{stored['function']}`, "
            "which is not a function made for passwords"
        )
    if stored["salt_bits"] < SHORTEST_SALT:
        problems.append(f"{host}: a password is salted with {stored['salt_bits']} bits only")
    _none(problems)


def test_the_site_holds_the_realm_the_product_defines(site: Site) -> None:
    """The realm's settings are the product's, and each entitlement profile has its group."""
    host, provider = _provider(site)
    held = provider["realm"]
    problems = []
    for name, wanted in settings().items():
        found = held["settings"][name]
        if isinstance(wanted, list) and isinstance(found, list):
            wanted, found = sorted(wanted), sorted(found)
        if found != wanted:
            problems.append(f"{host}: the realm's `{name}` is {found!r}, not {wanted!r}")
    missing = {profile.id for profile in platform_profiles().profiles} - set(held["groups"])
    if missing:
        problems.append(f"{host}: the realm has no group for {', '.join(sorted(missing))}")
    _none(problems)


def test_common_passwords_are_refused(site: Site) -> None:
    """Passwords known to be commonly used are refused, even when they meet the length rules."""
    host, trial = _trial(site)
    tried = trial.get("common_passwords")
    if not tried:
        pytest.fail(f"{host}: no commonly used password was tried")
    _none(
        [
            f"{host}: the commonly used password `{item['password']}` is taken"
            for item in tried
            if item["taken"]
        ]
        + [
            f"{host}: the commonly used password `{item['password']}` could not be tried"
            for item in tried
            if item["taken"] is None
        ]
    )


def test_a_temporary_password_must_be_changed_before_a_session_opens(site: Site) -> None:
    """A first password marked temporary opens no session until it is replaced."""
    host, trial = _trial(site)
    seen = trial.get("temporary_password")
    if seen is None or "refused" in seen:
        pytest.fail(f"{host}: a temporary password could not be tried ({seen})")
    problems = []
    if seen["opened"]:
        problems.append(f"{host}: a session opened with a temporary password still in place")
    if seen["asked"] != "renewal":
        problems.append(
            f"{host}: after a temporary password the provider asks for {seen['asked']}, "
            "not a password renewal"
        )
    _none(problems)


def test_no_account_holds_identifying_and_pseudonymised_profiles(site: Site) -> None:
    """No live account belongs to both an identifying profile and a research-data profile."""
    host, provider = _provider(site)
    conflicts = provider.get("conflicting_accounts") or []
    _none(
        [
            f"{host}: `{person['username']}` holds {', '.join(person['groups'])}"
            for person in conflicts
        ]
    )


def test_identity_managers_can_create_accounts(site: Site) -> None:
    """The identity-manager group holds the realm-management roles that create accounts."""
    host, provider = _provider(site)
    if provider.get("manager_roles") is None:
        pytest.fail(f"{host}: the identity-manager group is missing")
    missing = set(MANAGER_ROLES) - set(provider["manager_roles"])
    _none([f"{host}: identity managers lack the `{role}` role" for role in sorted(missing)])


def test_administration_passwords_are_renewed_on_a_schedule(site: Site) -> None:
    """Privileged passwords older than the schedule get UPDATE_PASSWORD; the timer is armed."""
    host, provider = _provider(site)
    host, trial = _trial(site)
    renewal = provider.get("renewal") or {}
    problems = []
    if not renewal.get("tool") or not renewal.get("wrapper"):
        problems.append(f"{host}: the renewal tool is not installed")
    timer = renewal.get("timer") or {}
    if {name: timer.get(name) for name in RUNNING} != RUNNING:
        problems.append(f"{host}: the renewal timer is not running, or not at boot")
    if int(renewal.get("days") or 0) != 365:
        problems.append(f"{host}: administration passwords renew after {renewal.get('days')} days")
    seen = trial.get("renewal") or {}
    if not seen.get("made") or not seen.get("joined") or not seen.get("aged"):
        problems.append(f"{host}: a privileged password could not be aged for the trial ({seen})")
    elif "UPDATE_PASSWORD" in (seen.get("before") or []):
        problems.append(f"{host}: the privileged account already had to renew before the tool ran")
    elif "UPDATE_PASSWORD" not in (seen.get("after") or []):
        problems.append(
            f"{host}: an aged privileged password was not asked to renew (ran={seen.get('ran')})"
        )
    _none(problems)


def test_sign_ins_and_refusals_reach_the_trace_store(site: Site) -> None:
    """The collector shows who signed in, who was refused, and what an administrator did.

    Looked for under the identifier of the trial's person: the session it
    opened, the wrong code it gave, and its own creation.
    """
    host, trial = _trial(site)
    traced = trial.get("traced")
    if traced is None:
        pytest.fail(f"{host}: the identity provider's host keeps no trace store to look in")
    _none(
        [
            f"{host}: the trace store does not show {said}"
            for what, said in (
                ("sign_in", "the session the trial's person opened"),
                ("refusal", "the wrong code the trial's person gave"),
                ("administration", "the creation of the trial's person"),
            )
            if not traced[what]
        ]
    )
