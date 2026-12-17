# Sourced only by the isolated publisher's trusted git push steps.
# Scope authentication to https://github.com and this process tree; do not
# persist credentials or write the derived Basic header to workflow logs.
export GIT_CONFIG_COUNT=1
export GIT_CONFIG_KEY_0=http.https://github.com/.extraheader
GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $(printf 'x-access-token:%s' "${ATLAS_MA_PUSH_TOKEN:?}" | base64 -w0)"
export GIT_CONFIG_VALUE_0
unset ATLAS_MA_PUSH_TOKEN
