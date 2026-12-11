#!/bin/sh
# The public key the deployment handed over for a platform host, if any: the
# lab plays the hospital's team that lets it into the storage.
set -eu
case "$1" in
    *[!a-z0-9-]* | "") exit 0 ;;
esac
if [ -f "/etc/lab/backups/$1.pub" ]; then
    cat "/etc/lab/backups/$1.pub"
fi
