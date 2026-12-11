# 4. Python for the platform's own code

Status: accepted

## Context

Beyond configuring existing software, the platform has code of its own: the compliance engine, the intake and pseudonymisation services, the workspace provisioner, the export airlock, later the portal. Hospital IT and data teams must be able to read and maintain it, and it handles the most sensitive steps of the pipeline.

## Decision

One language: Python, at the version Debian 13 ships (3.13), so the code runs on the hosts' own interpreter as well as in containers.

- Typed throughout and checked by mypy in strict mode; linted and formatted by ruff; tested by pytest with branch coverage of at least 90 %.
- A small dependency budget. Each runtime dependency must earn its place; the standard library is preferred when it is enough. Dependencies are locked with hashes (`uv.lock`).
- The toolchain is pinned in the repository (`mise.toml`, `.python-version`, `uv.lock`): two checkouts of one revision build the same thing.
- Deployment proofs are pytest tests too, so one runner and one evidence format serve both scopes.

## Consequences

- Ansible, the compliance engine and the data services share a language, a toolchain and a test runner.
- Every dependency is part of what a hospital must mirror and what a release's software bill of materials lists.
- Cryptography comes from the standard library and from vetted libraries, never from code written here.
