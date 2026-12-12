"""What the deployment tells the service of the intake zone about its site."""

from __future__ import annotations

import grp
import pwd
from pathlib import Path

from pydantic import Field, ValidationError

from eds.compliance.model import Model
from eds.intake.transit import Places


class SettingsError(Exception):
    """The service's settings cannot be used."""


class Server(Model):
    host: str
    port: int = Field(ge=1, le=65535)


class Servers(Model):
    """Where the database of each zone is."""

    nominative: Server
    warehouse: Server


class Settings(Model):
    """`intake.json`, which the role `intake` writes."""

    deposits: Path
    transit: Path
    account: str
    largest_gib: int = Field(ge=1)
    catalogue: Path
    # Where the copies of their data people asked for wait to be handed over.
    answers: Path
    databases: Servers

    @property
    def largest_bytes(self) -> int:
        return self.largest_gib * 1024**3

    def places(self) -> Places:
        try:
            owner = pwd.getpwnam(self.account)
            group = grp.getgrgid(owner.pw_gid)
        except KeyError:
            raise SettingsError(f"this host has no account `{self.account}`") from None
        return Places(self.deposits, self.transit, owner.pw_uid, group.gr_gid)


def read[Told: Model](path: Path, shape: type[Told]) -> Told:
    """What a file of settings says, or which of its fields are wrong, without their value."""
    try:
        return shape.model_validate_json(path.read_bytes())
    except OSError as error:
        raise SettingsError(f"{path}: cannot be read: {error.strerror}") from error
    except ValidationError as error:
        where = ", ".join(".".join(map(str, item["loc"])) or "JSON" for item in error.errors())
        raise SettingsError(f"{path}: is not written as it should be: {where}") from error


def read_settings(path: Path) -> Settings:
    return read(path, Settings)
