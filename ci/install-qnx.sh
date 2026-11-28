#!/usr/bin/env bash
# Installs QNX Software Center + QNX SDP 8.0 on a Linux CI runner.
# Needs MYQNX_USER and MYQNX_PASSWORD in the environment (GitHub secrets).
# Credentials are written only to a 0600 options file and a cookie jar in a
# temp dir that is deleted on exit; nothing here echoes them.
set -euo pipefail
set +x

: "${MYQNX_USER:?MYQNX_USER secret missing}"
: "${MYQNX_PASSWORD:?MYQNX_PASSWORD secret missing}"

QSC_URL="https://www.qnx.com/download/download/79441/qnx-setup-2.0.4-202501021438-linux.run"
QSC_MD5="bca161a97ab3e14189cf8e7c8227fb7d"
DEST="${QNX_DEST:-$HOME/qnx800}"
BASELINE="${QNX_BASELINE:-com.qnx.qnx800}"

secret_dir="$(mktemp -d)"
chmod 700 "$secret_dir"
trap 'rm -rf "$secret_dir"' EXIT
jar="$secret_dir/cookies"
opts="$secret_dir/creds.opts"
umask 077
printf -- '-myqnx.user=%s\n-myqnx.password=%s\n' "$MYQNX_USER" "$MYQNX_PASSWORD" > "$opts"

# Everything the Software Center prints goes through scrub(): it hides the
# account email (also in the a_b_com form QSC uses in cache paths) and
# licence keys, because logs of a public repo are public.
user_alt="$(printf '%s' "$MYQNX_USER" | tr '@.' '__')"
scrub() {
  sed -u -E \
    -e "s/$(printf '%s' "$MYQNX_USER" | sed 's/[.[\*^$/]/\\&/g')/<user>/g" \
    -e "s/$(printf '%s' "$user_alt" | sed 's/[.[\*^$/]/\\&/g')/<user>/g" \
    -e 's/[A-Z0-9]{4}(-[A-Z0-9]{4}){4}/<licence-key>/g' \
    -e '/[Pp]assword/d'
}
clt() { "$CLT" "$@" 2>&1 | tr '\b' '\n' | grep -v '^ *[0-9]*% *$' | scrub; return "${PIPESTATUS[0]}"; }

echo "== myQNX web login"
curl -sS -o /dev/null -c "$jar" -b "$jar" \
  --form-string "userlogin=$MYQNX_USER" --form-string "password=$MYQNX_PASSWORD" \
  --form-string "UseCookie=1" https://www.qnx.com/account/login.html

echo "== download QNX Software Center installer"
curl -sS -L --retry 4 --retry-all-errors --retry-delay 10 -C - -b "$jar" -o "$secret_dir/qnx-setup.run" "$QSC_URL"
got="$(md5sum "$secret_dir/qnx-setup.run" | cut -d' ' -f1)"
echo "md5 $got (expected $QSC_MD5), size $(stat -c %s "$secret_dir/qnx-setup.run")"
if [ "$got" != "$QSC_MD5" ]; then
  echo "Installer checksum mismatch (login probably failed; got an HTML page)." >&2
  head -c 300 "$secret_dir/qnx-setup.run" | tr -cd '[:print:]\n' | scrub >&2 || true
  exit 1
fi

echo "== install Software Center (headless)"
mkdir -p "$HOME/.qnx"
chmod +x "$secret_dir/qnx-setup.run"
"$secret_dir/qnx-setup.run" force-override disable-auto-start agree-to-license-terms "$HOME/qnxinstall" > /dev/null
CLT="$HOME/qnxinstall/qnxsoftwarecenter/qnxsoftwarecenter_clt"

if [ "${QNX_PROBE:-0}" = 1 ]; then
  echo "== CLI options about licences, baselines and mirroring"
  clt -help | grep -iE 'licen|activ|baseline|mirror|deploy|seat' || true
  echo "== licence keys on the account (masked)"
  clt @"$opts" -syncLicenseKeys | tail -5 || true
  clt -listLicenseKeys | tail -15 || true
  exit 0
fi

# The free licence is activated on this throwaway runner only for the
# duration of the job and released again on exit, so runs don't use up
# activations.
deactivate() { echo "== release licence activation"; clt @"$opts" -deactivateAll | tail -3 || true; }
trap 'deactivate; rm -rf "$secret_dir"' EXIT

echo "== licence"
clt @"$opts" -syncLicenseKeys | tail -3
clt @"$opts" -activateAll | tail -5

echo "== mirror qnx800 metadata"
clt @"$opts" -mirrorBaseline qnx800 | tail -5

install_sdp() {
  local rc=0
  "$CLT" @"$opts" -cleanInstall -destination "$DEST" -installBaseline "$BASELINE" > "$secret_dir/install.log" 2>&1 || rc=$?
  tr '\b' '\n' < "$secret_dir/install.log" | grep -v '^ *[0-9]*% *$' | scrub | tail -25
  return $rc
}

echo "== install $BASELINE into $DEST"
set +e
install_sdp
set -e
if grep -q "License key is not activated" "$secret_dir/install.log"; then
  # The account's key is named in the error; activate it for this job
  # without ever printing it.
  key="$(grep -oE '[A-Z0-9]{4}(-[A-Z0-9]{4}){4}' "$secret_dir/install.log" | head -1)"
  echo "== activating the account licence for this job"
  clt @"$opts" -addLicenseKey "$key" | tail -5
  # QNX's download server (support7.qnx.com) sometimes times out on connect;
  # the installer resumes from its cache, so retry a few times.
  for attempt in 1 2 3 4; do
    echo "== install $BASELINE (attempt $attempt)"
    if install_sdp; then break; fi
    grep -q "Connect timed out\|Read timed out\|Unable to read repository" "$secret_dir/install.log" || break
    sleep $((attempt * 20))
  done
fi
[ -f "$DEST/qnxsdp-env.sh" ] || { echo "SDP install failed" >&2; exit 1; }

echo "== verify"
ls "$DEST" | head -20
# shellcheck disable=SC1091
source "$DEST/qnxsdp-env.sh" > /dev/null
qcc -V 2>&1 | head -5 || true
command -v mkqnximage || echo "mkqnximage not on PATH"

# Optional follow-up (build, image, run) while the licence is still active.
if [ -n "${QNX_AFTER:-}" ]; then
  echo "== running $QNX_AFTER"
  # shellcheck disable=SC1090
  source "$QNX_AFTER"
fi
