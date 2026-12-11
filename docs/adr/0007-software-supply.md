# 7. Hosts receive software from Debian or from a checked lock

Status: accepted

## Context

No host of the platform reaches the Internet ([ADR 6](0006-flow-matrix.md)); packages come from the mirror the hospital provides. Some of what the platform needs is not packaged by Debian: the certificate authority first, the secrets store and the identity provider later. Letting hosts download it would open the flow the référentiel wants closed. Asking each site to run a mirror of third-party repositories would put one more service, and one more thing to audit, on the hospital's side.

## Decision

- **Two sources, no third.** A host installs Debian packages from the site's mirror, and nothing else except the files of one lock: `deploy/roles/software/vars/main.yml`. Each entry names a piece of software, its version, its licence, its publisher's URL and the SHA-256 of the file for each architecture.
- **Fetched by the machine that deploys, never by a host.** The deploying machine downloads each file once, checks it against the lock and hands it to the hosts over the administration channel, which already exists. A file that does not match is not installed.
- **A deploying machine without Internet works too.** The site puts the files in the same directory by hand; they are checked against the same lock.
- **Packages, where the publisher makes them.** Software is installed as a Debian package when one exists, so that the host's package database, and whatever scans it, sees it.
- **Raising a version is a reviewed change** to the lock, taken from the publisher's signed release, deployed on the lab and proven there before it reaches a site.

## Consequences

- The lock is the list of everything on a host that Debian's security updates do not cover. Watching those projects for vulnerabilities is the platform's job, release after release. Note, 2026-12-11: nothing automated does that watching yet. Dependabot follows the Python dependencies, the workflows' actions and the lab's image, not the lock: its versions are raised by hand.
- Large files travel over SSH through the bastion: slower than a mirror, and of no importance at the scale of a deployment.
- Container images, when the platform runs some, follow the same path: pinned by digest in the lock, loaded from a file. A registry on the hospital's side would be one more declared flow and is not needed for this. Note, 2026-12-11: the platform runs no container on a host, and the lock holds no image.
