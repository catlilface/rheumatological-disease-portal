#!/bin/sh
# Extend an existing trust bundle without rotating or modifying its identities.
set -eu
umask 077
root=${MIS_SECRET_DIR:-.secrets}
mkdir -p "$root"
if command -v cygpath >/dev/null 2>&1; then root=$(cygpath -am "$root"); else root=$(cd "$root" && pwd -P); fi
case ${1:-content} in
 content) service=content; prior='iam bff screening'; old=$root/portal-tls-v2; dest=$root/portal-tls-v3; sh infra/db/prepare-iam.sh ;;
 cabinet) service=cabinet; prior='iam bff screening content'; old=$root/portal-tls-v3; dest=$root/portal-tls-v4; sh "$0" content ;;
 documents) service=documents; prior='iam bff screening'; old=$root/portal-tls-v4; dest=$root/portal-tls-v5; sh "$0" cabinet ;;
 *) exit 2 ;;
esac
reuse=
if [ "$service" = documents ] && [ -d "$root/portal-tls-v2/documents" ]; then reuse=$root/portal-tls-v2/documents; fi
leaves=$service
[ "$service" != cabinet ] || leaves='cabinet reporting'
lock=$root/.$service-tls-upgrade.lock
mkdir "$lock" || exit 1
tmp=
cleanup() { if [ -n "$tmp" ]; then case $tmp in "$root"/.tls-stage.*) rm -rf -- "$tmp" ;; *) exit 1 ;; esac; fi; rmdir "$lock"; }
trap cleanup EXIT
validate() {
 for name in $prior $leaves; do
   dir=$1/$name
   for f in tls.key tls.crt ca.crt; do test -s "$dir/$f" || return 1; done
   pub=$(openssl pkey -in "$dir/tls.key" -pubout 2>/dev/null | openssl dgst -sha256)
   cert=$(openssl x509 -in "$dir/tls.crt" -pubkey -noout 2>/dev/null | openssl dgst -sha256)
   [ "$pub" = "$cert" ] || return 1
   original=$old/$name
   if [ -n "$reuse" ] && [ "$name" = documents ]; then original=$reuse; fi
   if [ -d "$original" ]; then
     cmp "$original/tls.key" "$dir/tls.key" >/dev/null || return 1
     cmp "$original/tls.crt" "$dir/tls.crt" >/dev/null || return 1
   fi
   openssl verify -CAfile "$dir/ca.crt" -purpose sslserver -verify_hostname iam "$1/iam/tls.crt" >/dev/null || return 1
 done
 for leaf in $leaves; do openssl verify -CAfile "$1/iam/ca.crt" -purpose sslclient "$1/$leaf/tls.crt" >/dev/null || return 1; done
 openssl verify -CAfile "$1/bff/ca.crt" -purpose sslserver -verify_hostname "$service" "$1/$service/tls.crt" >/dev/null || return 1
 openssl verify -CAfile "$1/$service/ca.crt" -purpose sslclient "$1/bff/tls.crt" >/dev/null || return 1
}
if [ -e "$dest" ] || [ -L "$dest" ]; then validate "$dest" || { echo "Invalid existing TLS bundle $dest; refusing replacement" >&2; exit 1; }; exit 0; fi
tmp=$(mktemp -d "$root/.tls-stage.XXXXXXXX")
mkdir "$tmp/bundle"
if [ -n "$reuse" ]; then
 mkdir "$tmp/bundle/documents"
 cp "$reuse/tls.key" "$reuse/tls.crt" "$tmp/bundle/documents/"
 : > "$tmp/ca.crt" # the v2 issuer is already trusted by v4
else
 export MSYS2_ARG_CONV_EXCL="${MSYS2_ARG_CONV_EXCL:-};/CN="
 printf '[req]\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\n[ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\nsubjectKeyIdentifier=hash\n' > "$tmp/req.cnf"
 openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 -subj "/CN=local MIS $service CA" -config "$tmp/req.cnf" -keyout "$tmp/ca.key" -out "$tmp/ca.crt" 2>/dev/null
 for leaf in $leaves; do
   mkdir "$tmp/bundle/$leaf"
   openssl req -new -newkey rsa:2048 -nodes -config "$tmp/req.cnf" -subj "/CN=$leaf" -keyout "$tmp/bundle/$leaf/tls.key" -out "$tmp/leaf.csr" 2>/dev/null
   printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth,clientAuth\nsubjectAltName=DNS:%s,DNS:localhost\n' "$leaf" > "$tmp/ext"
   openssl x509 -req -in "$tmp/leaf.csr" -CA "$tmp/ca.crt" -CAkey "$tmp/ca.key" -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 -extfile "$tmp/ext" -out "$tmp/bundle/$leaf/tls.crt" 2>/dev/null
 done
fi
for name in $prior; do mkdir "$tmp/bundle/$name"; cp "$old/$name/tls.key" "$old/$name/tls.crt" "$tmp/bundle/$name/"; done
for name in $prior $leaves; do
 cat "$old/iam/ca.crt" "$tmp/ca.crt" > "$tmp/bundle/$name/ca.crt"
 chmod 755 "$tmp/bundle/$name"; chmod 444 "$tmp/bundle/$name/"*
done
validate "$tmp/bundle" || { echo "Invalid staged TLS bundle for $service; nothing published" >&2; exit 1; }
mv "$tmp/bundle" "$dest"
