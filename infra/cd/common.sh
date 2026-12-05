#!/usr/bin/env bash
# Shared validation for arguments used in SSH commands and filesystem paths.
cd_fail() { echo "$*" >&2; exit 1; }
cd_tag() {
    [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || cd_fail 'Invalid release tag'
}
cd_project() {
    [[ "$1" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || cd_fail 'Invalid Compose project name'
}
cd_root() {
    [[ "$1" =~ ^/[A-Za-z0-9_./-]+$ && "$1" != / && "$1" != */ &&
       "$1" != *//* && "$1" != */../* && "$1" != */.. &&
       "$1" != */./* && "$1" != */. ]] || cd_fail 'Invalid DEPLOY_PATH'
}
