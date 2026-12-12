# Lab machines, as containers running systemd.
#
# `host` is what a hospital hands over as a blank Debian 13 server: an SSH
# server, an administrator account, Python for Ansible, sudo. Everything the
# platform needs is installed by the platform.
#
# `site` is the hospital's side of the lab: the package proxy its servers are
# allowed to use, the storage they save to, the directory people sign in with
# and the mail relay, on a machine that is not part of the platform.
FROM debian:13@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2 AS host

RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ca-certificates \
        dbus \
        iproute2 \
        openssh-server \
        python3 \
        sudo \
        systemd \
        systemd-sysv \
    && rm -rf /var/lib/apt/lists/* \
    # Units that make no sense without hardware or a console.
    && systemctl mask \
        console-getty.service \
        getty@.service \
        systemd-firstboot.service \
        systemd-modules-load.service \
        systemd-udevd.service \
    && rm -f /etc/ssh/ssh_host_*

COPY lab-host-setup.sh /usr/local/sbin/lab-host-setup
COPY lab-host-setup.service /etc/systemd/system/lab-host-setup.service
RUN chmod 0755 /usr/local/sbin/lab-host-setup \
    && systemctl enable lab-host-setup.service ssh.service

STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]

FROM host AS site

# The directory starts on its local socket only, until its first boot gives
# it a certificate (`lab-directory-setup`).
RUN printf '%s\n' \
        'slapd slapd/no_configuration boolean false' \
        'slapd slapd/domain string hospital.test' \
        'slapd slapd/organization string Hospital' \
    | debconf-set-selections \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install --yes --no-install-recommends \
        apt-cacher-ng \
        ldap-utils \
        openssl \
        python3-aiosmtpd \
        slapd \
    && rm -rf /var/lib/apt/lists/* \
    && sed -i 's|^SLAPD_SERVICES=.*|SLAPD_SERVICES="ldapi:///"|' /etc/default/slapd \
    && systemctl enable apt-cacher-ng.service

COPY lab-directory-setup.sh /usr/local/sbin/lab-directory-setup
COPY lab-directory-setup.service /etc/systemd/system/lab-directory-setup.service
RUN chmod 0755 /usr/local/sbin/lab-directory-setup \
    && systemctl enable lab-directory-setup.service

# The mail relay, which takes what is written to the data-protection officer.
COPY lab-mail-relay.py /usr/local/lib/lab-mail-relay.py
COPY lab-mail-relay.service /etc/systemd/system/lab-mail-relay.service
RUN systemctl enable lab-mail-relay.service

# The backup storage: an SFTP account per platform host, named after it.
COPY lab-backup-storage.conf /etc/ssh/sshd_config.d/lab-backup-storage.conf
COPY lab-backup-key.sh /usr/local/sbin/lab-backup-key
RUN chmod 0755 /usr/local/sbin/lab-backup-key \
    && groupadd --system backups \
    && for host in adm svc nom eds esp; do \
        useradd --system --no-user-group --gid backups --home-dir "/srv/backups/$host" \
            --shell /usr/sbin/nologin "$host" \
        && install -d -m 0755 -o root -g root "/srv/backups/$host" \
        && install -d -m 0700 -o "$host" -g backups "/srv/backups/$host/repository"; \
    done
