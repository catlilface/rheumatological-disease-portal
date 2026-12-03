#!/bin/sh
# Extend trust for AI without replacing any existing service identity or bundle.
set -eu
umask 077
root=${MIS_SECRET_DIR:-.secrets}
mkdir -p "$root"
if command -v cygpath >/dev/null 2>&1; then root=$(cygpath -am "$root"); else root=$(cd "$root" && pwd -P); fi
old=$root/portal-tls-v3
dest=$root/portal-tls-v4
lock=$root/.ai-tls-upgrade.lock
if ! mkdir "$lock" 2>/dev/null; then echo 'TLS preparation is already running' >&2; exit 1; fi
tmp=
cleanup() {
    if [ -n "$tmp" ]; then
        case $tmp in "$root"/.ai-tls.*) rm -rf -- "$tmp" ;; *) echo 'Refusing invalid staging cleanup' >&2 ;; esac
    fi
    rmdir "$lock"
}
trap cleanup EXIT
export MSYS2_ARG_CONV_EXCL="${MSYS2_ARG_CONV_EXCL:-};/CN="
sh infra/db/prepare-content-tls.sh
validate() {
    for name in iam bff screening content ai; do
        for f in ca.crt tls.crt tls.key; do test -s "$dest/$name/$f" || return 1; done
        a=$(openssl pkey -in "$dest/$name/tls.key" -pubout 2>/dev/null | openssl dgst -sha256)
        b=$(openssl x509 -in "$dest/$name/tls.crt" -pubkey -noout 2>/dev/null | openssl dgst -sha256)
        [ "$a" = "$b" ] || return 1
    done
    for name in iam bff screening content; do
        cmp "$old/$name/tls.key" "$dest/$name/tls.key" >/dev/null || return 1
        cmp "$old/$name/tls.crt" "$dest/$name/tls.crt" >/dev/null || return 1
    done
    openssl verify -CAfile "$dest/bff/ca.crt" -purpose sslserver -verify_hostname ai "$dest/ai/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/iam/ca.crt" -purpose sslclient "$dest/ai/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/ai/ca.crt" -purpose sslserver -verify_hostname iam "$dest/iam/tls.crt" >/dev/null || return 1
    openssl verify -CAfile "$dest/ai/ca.crt" -purpose sslclient "$dest/bff/tls.crt" >/dev/null || return 1
}
if [ -e "$dest" ]; then
    validate || { echo 'Existing AI TLS bundle is incomplete or inconsistent; refusing replacement' >&2; exit 1; }
    exit 0
fi
tmp=$(mktemp -d "$root/.ai-tls.XXXXXXXX")
printf '[req]\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\n[ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\nsubjectKeyIdentifier=hash\n' > "$tmp/req.cnf"
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 -subj '/CN=local MIS AI CA' -config "$tmp/req.cnf" \
    -keyout "$tmp/ca.key" -out "$tmp/ca.crt" 2>/dev/null
mkdir "$tmp/ai"
openssl req -new -newkey rsa:2048 -nodes -config "$tmp/req.cnf" -subj '/CN=ai' \
    -keyout "$tmp/ai/tls.key" -out "$tmp/ai.csr" 2>/dev/null
printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth,clientAuth\nsubjectAltName=DNS:ai,DNS:localhost\n' > "$tmp/ext"
openssl x509 -req -in "$tmp/ai.csr" -CA "$tmp/ca.crt" -CAkey "$tmp/ca.key" \
    -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 -extfile "$tmp/ext" -out "$tmp/ai/tls.crt" 2>/dev/null
for name in iam bff screening content; do
    mkdir "$tmp/$name"
    cp "$old/$name/tls.key" "$old/$name/tls.crt" "$tmp/$name/"
done
for name in iam bff screening content ai; do
    cat "$old/iam/ca.crt" "$tmp/ca.crt" > "$tmp/$name/ca.crt"
    chmod 755 "$tmp/$name"; chmod 444 "$tmp/$name/"*
done
mkdir "$tmp/bundle"
mv "$tmp/iam" "$tmp/bff" "$tmp/screening" "$tmp/content" "$tmp/ai" "$tmp/bundle/"
mv "$tmp/bundle" "$dest"
validate
