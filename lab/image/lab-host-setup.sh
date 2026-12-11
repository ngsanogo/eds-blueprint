#!/bin/sh
# Boot of a lab machine: host keys, missing ones only; and, the first time
# only, the account the machine is installed with, whose public key the lab
# mounts. Stands in for the hospital's own provisioning, which happens once: a
# restarted machine does not give that account back what deployment took.
set -eu

installed=/var/lib/lab-host/installed

ssh-keygen -A >/dev/null

if [ -f "$installed" ]; then
    exit 0
fi
if ! id labadmin >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash labadmin
fi
install -d -m 0700 -o labadmin -g labadmin /home/labadmin/.ssh
install -m 0600 -o labadmin -g labadmin \
    /etc/lab/authorized_keys /home/labadmin/.ssh/authorized_keys
printf 'labadmin ALL=(ALL) NOPASSWD: ALL\n' >/etc/sudoers.d/lab-admin
chmod 0440 /etc/sudoers.d/lab-admin
install -d -m 0700 /var/lib/lab-host
touch "$installed"
