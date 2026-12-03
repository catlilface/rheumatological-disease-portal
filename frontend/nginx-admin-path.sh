#!/bin/sh
set -eu
path=${PORTAL_ADMIN_PATH-/admin}
# Validate before inserting into HTML. No regex, URL, query or SPA route collisions.
case "$path" in *[!A-Za-z0-9/_-]*|*//*|*/|'') valid=false;; /*) valid=true;; *) valid=false;; esac
first=${path#/}; first=$(printf '%s' "${first%%/*}" | tr '[:upper:]' '[:lower:]')
case "$first" in api|assets|scalar|_demo|policy|images|about|cabinet|community|doctor|documents|library|moderation|reports|results|screening|shared-report) valid=false;; esac
if [ "$valid" != true ] || [ "${#path}" -gt 200 ]; then echo 'Invalid PORTAL_ADMIN_PATH (expected an unused path like /staff/console)' >&2; exit 1; fi
sed "s|\(<meta name=\"portal-admin-path\" content=\"\)[^\"]*|\1$path|" /etc/nginx/portal-index.html > /usr/share/nginx/html/index.html
