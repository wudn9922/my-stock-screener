# Sourced only by the isolated publisher's trusted git push steps.
# Mask the derived token before installing the process-scoped Git header.
# Keep tracing off so neither token form can appear in shell trace output.
set +x
: "${ATLAS_MA_PUSH_TOKEN:?}"
atlas_ma_basic=$(printf 'x-access-token:%s' "$ATLAS_MA_PUSH_TOKEN" | base64 -w0)
test -n "$atlas_ma_basic" || return 1
printf '::add-mask::%s\n' "$atlas_ma_basic"

export GIT_CONFIG_COUNT=1
export GIT_CONFIG_KEY_0=http.https://github.com/.extraheader
export GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $atlas_ma_basic"
unset ATLAS_MA_PUSH_TOKEN atlas_ma_basic
