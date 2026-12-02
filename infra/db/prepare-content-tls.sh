#!/bin/sh
# Add Content trust without rotating any existing IAM/BFF/screening identity.
set -eu
umask 077
root=${MIS_SECRET_DIR:-.secrets}
mkdir -p "$root"
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -am "$root")
else
    root=$(cd "$root" && pwd -P)
fi
old=$root/portal-tls-v2
dest=$root/portal-tls-v3
lock=$root/.content-tls-upgrade.lock
if ! mkdir "$lock" 2>/dev/null; then echo 'TLS preparation is already running' >&2; exit 1; fi
tmp=
cleanup() {
    if [ -n "$tmp" ]; then
        case $tmp in
            "$root"/.content-tls.*) rm -rf -- "$tmp" ;;
            *) echo 'Refusing cleanup outside the TLS staging directory' >&2 ;;
        esac
    fi
    rmdir "$lock"
}
trap cleanup EXIT
# Git Bash otherwise rewrites OpenSSL's /CN= subject as a Windows path.
export MSYS2_ARG_CONV_EXCL="${MSYS2_ARG_CONV_EXCL:-};/CN="
sh infra/db/prepare-iam.sh
validate() {
    for name in iam bff screening content; do
        for f in ca.crt tls.crt tls.key; do test -s "$dest/$name/$f" || return 1; done
        key_public=$(openssl pkey -in "$dest/$name/tls.key" -pubout 2>/dev/null | openssl dgst -sha256)
        certificate_public=$(openssl x509 -in "$dest/$name/tls.crt" -pubkey -noout 2>/dev/null | openssl dgst -sha256)
        [ "$key_public" = "$certificate_public" ] || return 1
    done
    for name in iam bff screening; do
        cmp "$old/$name/tls.key" "$dest/$name/tls.key" >/dev/null || return 1
        cmp "$old/$name/tls.crt" "$dest/$name/tls.crt" >/dev/null || return 1
    done
    openssl verify -CAfile "$dest/iam/ca.crt" -purpose sslclient "$dest/content/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/bff/ca.crt" -purpose sslserver -verify_hostname content "$dest/content/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/content/ca.crt" -purpose sslserver -verify_hostname iam "$dest/iam/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/content/ca.crt" -purpose sslclient "$dest/bff/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/screening/ca.crt" -purpose sslserver -verify_hostname iam "$dest/iam/tls.crt" >/dev/null || return 1
}
if [ -e "$dest" ]; then
    validate || { echo 'Existing TLS bundle is incomplete or inconsistent; refusing replacement' >&2; exit 1; }
    exit 0
fi
tmp=$(mktemp -d "$root/.content-tls.XXXXXXXX")
printf '[req]\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\n[ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\nsubjectKeyIdentifier=hash\n' > "$tmp/req.cnf"
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 -subj '/CN=local MIS Content CA' -config "$tmp/req.cnf" \
    -keyout "$tmp/ca.key" -out "$tmp/ca.crt" 2>/dev/null
mkdir "$tmp/content"
openssl req -new -newkey rsa:2048 -nodes -config "$tmp/req.cnf" -subj '/CN=content' \
    -keyout "$tmp/content/tls.key" -out "$tmp/content.csr" 2>/dev/null
printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth,clientAuth\nsubjectAltName=DNS:content,DNS:localhost\n' > "$tmp/ext"
openssl x509 -req -in "$tmp/content.csr" -CA "$tmp/ca.crt" -CAkey "$tmp/ca.key" \
    -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 -extfile "$tmp/ext" -out "$tmp/content/tls.crt" 2>/dev/null
for name in iam bff screening; do
    mkdir "$tmp/$name"
    cp "$old/$name/tls.key" "$old/$name/tls.crt" "$tmp/$name/"
done
for name in iam bff screening content; do
    cat "$old/iam/ca.crt" "$tmp/ca.crt" > "$tmp/$name/ca.crt"
    chmod 755 "$tmp/$name"
    chmod 444 "$tmp/$name/"*
done
# Rename only the new, private staging directory; old credentials stay intact.
mkdir "$tmp/bundle"
mv "$tmp/iam" "$tmp/bff" "$tmp/screening" "$tmp/content" "$tmp/bundle/"
mv "$tmp/bundle" "$dest"
validate
