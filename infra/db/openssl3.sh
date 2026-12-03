# Sourced by bootstrap scripts, including standalone TLS upgrades.
# macOS ships LibreSSL, which lacks verify -verify_hostname and Ed25519.
openssl3() { case $(openssl version 2>/dev/null) in 'OpenSSL 3.'*) return 0 ;; *) return 1 ;; esac; }
if ! openssl3 && [ "$(uname -s)" = Darwin ] && command -v brew >/dev/null 2>&1; then
    prefix=$(brew --prefix openssl@3 2>/dev/null) || prefix=
    if [ -n "$prefix" ] && [ -x "$prefix/bin/openssl" ]; then PATH=$prefix/bin:$PATH; export PATH; fi
fi
openssl3 || { echo 'prepare: OpenSSL 3 is required (on macOS: brew install openssl@3).' >&2; exit 1; }
