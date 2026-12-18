#!/usr/bin/env bash
# KnightHand VPS bootstrap — Matt pastes ONE line in the RDP terminal:
#   curl -fsSL https://raw.githubusercontent.com/mknight2690-sys/trading-dashboard/main/vps-bootstrap/bootstrap.sh | bash
# It installs Bill's SSH *public* key, enables SSH, downloads the
# secret-free KnightHand bundle (sha256-verified), runs the idempotent
# deploy (users, UFW incl. RDP 3389, fail2ban, venv, systemd units),
# generates MASTER_KEY on-box (never printed), starts the web app on
# 127.0.0.1:8000, then STOPS at the account-bound gates (DuckDNS,
# Google OAuth, Stripe webhook secret, Mexico OpenVPN) with exact
# instructions. Live trading stays OFF and fail-closed: no Mexico
# egress = no live orders, ever. Matt's own wallet/trader never runs
# here (WIN is sole live owner); per-user live is subscribed users'
# own keys only, paper is the default, and the VPS engine is still a
# stub (all-terms gate + shadow books wired, places no orders).
# No passwords are read by this script (sudo may prompt Matt himself).
# Idempotent: safe to paste again.
set -euo pipefail

BOOTSTRAP_VERSION='2026-12-18-allterms-rung1-v4'
PUBKEY='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIE9YKvPt5mJIfLt2WqSa7bN29clddKNhvq57SX7SpcNv hatch'
BUNDLE_URL='https://raw.githubusercontent.com/mknight2690-sys/trading-dashboard/main/vps-bootstrap/vps-knighthand.tar.gz'
BUNDLE_SHA256='c5c5e9ae5b251e28e8510e288f9282795d4e56474bfe557b0aba133de6f1c9b4'
DRY_RUN="${KH_BOOTSTRAP_DRY_RUN:-0}"
DEST="${KH_BOOTSTRAP_DEST:-$HOME/vps-knighthand-bundle}"
LOG_FILE="${KH_BOOTSTRAP_LOG:-$HOME/knighthand-bootstrap.log}"

say() { printf '%s\n' "$*"; printf '%s\n' "$*" >>"$LOG_FILE" 2>/dev/null || true; }

say "KnightHand bootstrap version: $BOOTSTRAP_VERSION"
say "bundle sha256 (expected): $BUNDLE_SHA256"

# --- 1. Install public key for the current user (and administrator) ---
install_key() {
  local home_dir="$1"
  mkdir -p "$home_dir/.ssh"
  touch "$home_dir/.ssh/authorized_keys"
  if ! grep -qxF "$PUBKEY" "$home_dir/.ssh/authorized_keys"; then
    printf '%s\n' "$PUBKEY" >> "$home_dir/.ssh/authorized_keys"
  fi
  chmod 700 "$home_dir/.ssh"
  chmod 600 "$home_dir/.ssh/authorized_keys"
  say "key installed: $home_dir/.ssh/authorized_keys"
}
install_key "$HOME"
if [ "$DRY_RUN" != "1" ] && [ "$HOME" != "/home/administrator" ] && [ -d /home/administrator ]; then
  sudo install -d -m 700 -o administrator -g administrator /home/administrator/.ssh
  sudo touch /home/administrator/.ssh/authorized_keys
  if ! sudo grep -qxF "$PUBKEY" /home/administrator/.ssh/authorized_keys; then
    printf '%s\n' "$PUBKEY" | sudo tee -a /home/administrator/.ssh/authorized_keys >/dev/null
  fi
  sudo chown administrator:administrator /home/administrator/.ssh/authorized_keys
  sudo chmod 600 /home/administrator/.ssh/authorized_keys
  say "key installed: /home/administrator/.ssh/authorized_keys"
fi

# --- 2. Enable SSH server (skip in dry-run) ---
if [ "$DRY_RUN" = "1" ]; then
  say "dry-run: would apt-get install openssh-server, enable ssh, ufw allow 22+3389"
else
  if ! command -v sshd >/dev/null 2>&1; then
    sudo apt-get update -y
    sudo apt-get install -y openssh-server curl ca-certificates
  fi
  sudo systemctl enable --now ssh || sudo systemctl enable --now sshd
  if command -v ufw >/dev/null 2>&1; then
    sudo ufw allow 22/tcp >/dev/null || true
    sudo ufw allow 3389/tcp >/dev/null || true
  fi
  say "ssh enabled: $(systemctl is-active ssh 2>/dev/null || systemctl is-active sshd 2>/dev/null || echo unknown)"
fi

# --- 3. Download + verify + extract the secret-free bundle ---
mkdir -p "$DEST"
TMP_TAR="$(mktemp --suffix=.tar.gz)"
TMP_PUB="$(mktemp)"
trap 'rm -f "$TMP_TAR" "$TMP_PUB"' EXIT
if [ -n "${KH_BOOTSTRAP_BUNDLE_FILE:-}" ]; then
  cp "$KH_BOOTSTRAP_BUNDLE_FILE" "$TMP_TAR"
else
  curl -fsSL "$BUNDLE_URL" -o "$TMP_TAR"
fi
echo "$BUNDLE_SHA256  $TMP_TAR" | sha256sum -c - >/dev/null
say "bundle sha256 verified: $BUNDLE_SHA256"
tar -xzf "$TMP_TAR" -C "$DEST"
say "bundle extracted: $DEST/vps-knighthand"
printf '%s\n' "$PUBKEY" > "$TMP_PUB"

print_gates() {
  say ""
  say "================ ACCOUNT-BOUND GATES — STOP HERE ================"
  say "The box is built as far as it can go without Matt's accounts."
  say "Nothing below is faked or auto-filled; live trading stays OFF"
  say "and fail-closed until every gate is genuinely done."
  say ""
  say "GATE 1 — DuckDNS (permanent URL): claim knighthand.duckdns.org"
  say "  at duckdns.org (claim is unconfirmed), then on the VPS:"
  say "    sudo install -m 600 -o root -g root /dev/null /etc/knighthand/duckdns.env"
  say "    sudoedit /etc/knighthand/duckdns.env   # DUCKDNS_SUBNAME=knighthand"
  say "    # DUCKDNS_TOKEN=<your token>  DUCKDNS_IPV4=<VPS public IPv4>"
  say "    sudo systemctl enable --now duckdns-update.timer"
  say "  Then re-run deploy with the domain for Caddy HTTPS:"
  say "    sudo $DEST/vps-knighthand/deploy/deploy.sh --domain knighthand.duckdns.org --enable-web"
  say ""
  say "GATE 2 — Google sign-in: create the OAuth client (steps in"
  say "  $DEST/vps-knighthand/deploy/GOOGLE_OAUTH.md), redirect URI"
  say "  https://knighthand.duckdns.org/auth/google/callback, then put"
  say "  GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET into"
  say "  /etc/knighthand/web.env (sudoedit) and:"
  say "    sudo systemctl restart knighthand-web"
  say "  Until then email/password login works; Google button is off."
  say ""
  say "GATE 3 — Stripe webhook secret: Stripe Dashboard -> Developers"
  say "  -> Webhooks -> the knighthand.duckdns.org endpoint -> reveal/"
  say "  roll the signing secret, put STRIPE_WEBHOOK_SECRET (and"
  say "  STRIPE_SECRET_KEY) into /etc/knighthand/web.env (sudoedit),"
  say "  restart knighthand-web. Never paste secrets into chat/git."
  say "  Until then subscriptions cannot be credited automatically."
  say ""
  say "GATE 4 — Mexico OpenVPN (live egress, fail-closed): supply the"
  say "  Mexico .ovpn + auth out-of-band (never in git/bundle/chat),"
  say "  then re-run deploy with --vpn-config <file>. Live orders"
  say "  refuse to fire unless /usr/local/bin/check-egress-mexico"
  say "  positively reports MX. Shared-IP routing is unconfirmed."
  say ""
  say "Also: back up MASTER_KEY from /etc/knighthand/web.env offline"
  say "(losing it makes stored user keys unrecoverable), and note the"
  say "per-user VPS engine is still a stub: all-terms gate + shadow"
  say "books wired, NO orders until the engine port + FUNDER field."
  say "================================================================"
}

if [ "$DRY_RUN" = "1" ]; then
  say "dry-run: would run deploy.sh --skip-caddy --tarball <bundle> (idempotent),"
  say "dry-run: generate MASTER_KEY on-box if absent, enable knighthand-web on 127.0.0.1:8000,"
  say "dry-run: leave live OFF, check Mexico egress gate, print account-bound gates."
  print_gates
  say "DONE (dry-run) — tell Bill: bootstrap dry-run done, version $BOOTSTRAP_VERSION"
  exit 0
fi

# --- 4. Idempotent deploy (no Caddy/domain yet, no live/paper enable) ---
ADMIN_USER='deploy'
if id administrator >/dev/null 2>&1; then ADMIN_USER='administrator'; fi
say "running deploy (idempotent, admin user: $ADMIN_USER, live stays OFF)..."
if ! sudo bash "$DEST/vps-knighthand/deploy/deploy.sh" \
      --skip-caddy \
      --admin-user "$ADMIN_USER" \
      --ssh-pubkey-file "$TMP_PUB" \
      --tarball "$TMP_TAR" \
      --app-port 8000 \
      --entrypoint-web app.py \
      --entrypoint-paper trader/runner.py \
      --entrypoint-live trader/runner.py; then
  say "STOPPED: deploy did not complete (see errors above). Fix and paste the one-liner again — it is idempotent."
  print_gates
  exit 1
fi
say "deploy complete"

# --- 5. Env: MASTER_KEY generated on-box once, never printed ---
sudo bash -s -- "$DEST" <<'EOS'
set -euo pipefail
DEST="$1"
ensure_env() { # file key value owner
  local file="$1" key="$2" value="$3" owner="$4"
  touch "$file"
  if ! grep -qE "^${key}=.+" "$file"; then
    printf '%s=%s\n' "$key" "$value" >> "$file"
  fi
  chown "$owner:$owner" "$file"; chmod 600 "$file"
}
# Non-secret Stripe IDs shipped in the bundle.
STRIPE_PRICE_ID="$(grep -E '^STRIPE_PRICE_ID=' "$DEST/vps-knighthand/deploy/stripe_ids.env" | cut -d= -f2- || true)"
STRIPE_PAYMENT_LINK_URL="$(grep -E '^STRIPE_PAYMENT_LINK_URL=' "$DEST/vps-knighthand/deploy/stripe_ids.env" | cut -d= -f2- || true)"
if ! grep -qE '^MASTER_KEY=.+' /etc/knighthand/web.env 2>/dev/null; then
  MK="$(python3 -c 'import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')"
  ensure_env /etc/knighthand/web.env  MASTER_KEY "$MK" kh-web
  ensure_env /etc/knighthand/live.env MASTER_KEY "$MK" kh-live
  unset MK
  echo "MASTER_KEY generated on-box (not printed) — back it up offline"
else
  # Keep live.env in sync with the existing web MASTER_KEY.
  MK="$(grep -E '^MASTER_KEY=' /etc/knighthand/web.env | head -1 | cut -d= -f2-)"
  ensure_env /etc/knighthand/live.env MASTER_KEY "$MK" kh-live
  unset MK
  echo "MASTER_KEY already present (preserved)"
fi
ensure_env /etc/knighthand/web.env HOST 127.0.0.1 kh-web
ensure_env /etc/knighthand/web.env PORT 8000 kh-web
ensure_env /etc/knighthand/web.env DATA_DIR /srv/knighthand/web kh-web
ensure_env /etc/knighthand/web.env KH_ENV production kh-web
ensure_env /etc/knighthand/web.env TRUST_PROXY 1 kh-web
ensure_env /etc/knighthand/web.env PUBLIC_BASE_URL https://knighthand.duckdns.org kh-web
ensure_env /etc/knighthand/web.env GOOGLE_REDIRECT_URI https://knighthand.duckdns.org/auth/google/callback kh-web
[ -n "$STRIPE_PRICE_ID" ] && ensure_env /etc/knighthand/web.env STRIPE_PRICE_ID "$STRIPE_PRICE_ID" kh-web
[ -n "$STRIPE_PAYMENT_LINK_URL" ] && ensure_env /etc/knighthand/web.env STRIPE_PAYMENT_LINK_URL "$STRIPE_PAYMENT_LINK_URL" kh-web
ensure_env /etc/knighthand/live.env  DATA_DIR /srv/knighthand/web kh-live
ensure_env /etc/knighthand/paper.env DATA_DIR /srv/knighthand/web kh-paper
EOS
say "env ready (secrets on-box only, 0600)"

# --- 6. Services: web on localhost; live/paper runners NOT enabled ---
sudo systemctl daemon-reload
sudo systemctl reset-failed knighthand-web || true
sudo systemctl enable --now knighthand-web
sleep 2
if curl -fsS --max-time 5 http://127.0.0.1:8000/healthz >/dev/null 2>&1 \
   || curl -fsS --max-time 5 http://127.0.0.1:8000/ >/dev/null 2>&1; then
  say "web app up: http://127.0.0.1:8000 (localhost only until DuckDNS+Caddy gate)"
else
  say "STOPPED: web app did not answer on 127.0.0.1:8000 — check: sudo journalctl -u knighthand-web -n 50"
  print_gates
  exit 1
fi
say "live trader: NOT enabled (stub engine + Mexico gate + subscriptions first)"
if [ -x /usr/local/bin/check-egress-mexico ]; then
  if /usr/local/bin/check-egress-mexico >/dev/null 2>&1; then
    say "egress gate: Mexico verified (live still needs engine port + gates)"
  else
    say "egress gate: NOT Mexico — live orders blocked, fail-closed as designed"
  fi
fi

# --- 7. Report + gates ---
say "user: $(id -un)  host: $(hostname)"
say "ips: $(hostname -I 2>/dev/null || true)"
say "public ip: $(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || echo unknown)"
print_gates
say "DONE — tell Bill: bootstrap done, version $BOOTSTRAP_VERSION"
