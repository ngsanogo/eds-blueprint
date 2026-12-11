#!/bin/sh
# First boot of the lab's site machine: the hospital's directory. Stands in
# for what the hospital already runs. It makes the hospital's own authority
# and the directory's certificate, the account the platform reads the
# directory as, and then lets the directory be reached over TLS only. The
# authority's root and the reader's password are what the hospital hands the
# platform's team: the lab copies them out (`make lab-up`).
#
# People are not made here: the deployment proofs make made-up ones, and
# remove them, as the hospital's team would.
set -eu

base=dc=hospital,dc=test
handed=/etc/lab/directory
tls=/etc/ldap/tls
done_mark=/var/lib/lab-directory/done

if [ -f "$done_mark" ]; then
    exit 0
fi

install -d -m 0700 /var/lib/lab-directory "$handed"
install -d -m 0750 -o root -g openldap "$tls"

# The hospital's authority, and the certificate its directory shows: named
# after the machine and its address, which is how the platform reaches it.
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$handed/root.key"
openssl req -x509 -new -key "$handed/root.key" -sha256 -days 365 \
    -subj "/O=Hospital/CN=Hospital root" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out "$handed/root.crt"
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$tls/directory.key"
openssl req -new -key "$tls/directory.key" -subj "/O=Hospital/CN=site" \
    -out /var/lib/lab-directory/directory.csr
printf '%s\n' \
    'subjectAltName=IP:10.213.7.5,DNS:site' \
    'extendedKeyUsage=serverAuth' \
    'keyUsage=critical,digitalSignature' >/var/lib/lab-directory/directory.ext
openssl x509 -req -in /var/lib/lab-directory/directory.csr -sha256 -days 365 \
    -CA "$handed/root.crt" -CAkey "$handed/root.key" -CAcreateserial \
    -extfile /var/lib/lab-directory/directory.ext -out "$tls/directory.crt"
chown root:openldap "$tls/directory.crt" "$tls/directory.key"
chmod 0640 "$tls/directory.crt" "$tls/directory.key"

# The reader's password, made here and handed over.
umask 077
reader=$(openssl rand -base64 30)
printf '%s' "$reader" >"$handed/reader-password"

# The directory: root administers it through its local socket; the reader
# reads people's entries, never their passwords; a person's password serves
# to sign in as that person; nobody else sees anything. Every bind is logged.
# Passwords are kept hashed with SHA-512 crypt, those set later included.
# shellcheck disable=SC2016 # crypt's own format, not the shell's
hashed='$6$%.16s'
ldapmodify -Q -Y EXTERNAL -H ldapi:/// <<EOF
dn: cn=config
changetype: modify
replace: olcPasswordCryptSaltFormat
olcPasswordCryptSaltFormat: $hashed
-
replace: olcTLSCertificateFile
olcTLSCertificateFile: $tls/directory.crt
-
replace: olcTLSCertificateKeyFile
olcTLSCertificateKeyFile: $tls/directory.key
-
replace: olcTLSProtocolMin
olcTLSProtocolMin: 3.3
-
replace: olcLogLevel
olcLogLevel: stats

dn: olcDatabase={-1}frontend,cn=config
changetype: modify
replace: olcPasswordHash
olcPasswordHash: {CRYPT}

dn: olcDatabase={1}mdb,cn=config
changetype: modify
replace: olcRootDN
olcRootDN: gidNumber=0+uidNumber=0,cn=peercred,cn=external,cn=auth
-
delete: olcRootPW
-
replace: olcAccess
olcAccess: {0}to attrs=userPassword by anonymous auth by * none
olcAccess: {1}to dn.subtree="ou=people,$base" by dn.exact="cn=platform-reader,ou=services,$base" read by * none
olcAccess: {2}to * by * none
EOF

ldapadd -Q -Y EXTERNAL -H ldapi:/// <<EOF
dn: ou=people,$base
objectClass: organizationalUnit
ou: people

dn: ou=services,$base
objectClass: organizationalUnit
ou: services

dn: cn=platform-reader,ou=services,$base
objectClass: applicationProcess
objectClass: simpleSecurityObject
cn: platform-reader
userPassword: $(slappasswd -h '{CRYPT}' -c "$hashed" -T "$handed/reader-password")
EOF

# From now on, over TLS only, and on the local socket.
sed -i 's|^SLAPD_SERVICES=.*|SLAPD_SERVICES="ldaps:/// ldapi:///"|' /etc/default/slapd
systemctl restart slapd.service
touch "$done_mark"
