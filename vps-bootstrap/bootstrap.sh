#!/usr/bin/env bash
# KnightHand VPS bootstrap — Matt pastes ONE line in the RDP terminal:
#   curl -fsSL https://raw.githubusercontent.com/mknight2690-sys/trading-dashboard/main/vps-bootstrap/bootstrap.sh | bash
# It installs Bill's SSH *public* key, enables SSH, downloads the
# secret-free KnightHand bundle, and prints DONE. No passwords are read,
# stored, or sent anywhere. Password auth is left ON (no lockout risk);
# Bill hardens SSH only after key login is proven from his side.
# Idempotent: safe to paste again.
set -euo pipefail

PUBKEY='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIE9YKvPt5mJIfLt2WqSa7bN29clddKNhvq57SX7SpcNv hatch'
BUNDLE_URL='https://raw.githubusercontent.com/mknight2690-sys/trading-dashboard/main/vps-bootstrap/vps-knighthand.tar.gz'
BUNDLE_SHA256='ad96f3dab4d24603833f43a2ff2ce591dc728aa50f90ab1fd53487ce7f2b00ce'
DRY_RUN="${KH_BOOTSTRAP_DRY_RUN:-0}"
DEST="${KH_BOOTSTRAP_DEST:-$HOME/vps-knighthand-bundle}"

say() { printf '%s\n' "$*"; }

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
  printf '%s\n' "$PUBKEY" | sudo tee -a /home/administrator/.ssh/authorized_keys >/dev/null
  sudo sort -u -o /home/administrator/.ssh/authorized_keys /home/administrator/.ssh/authorized_keys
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
TMP_TAR="$(mktemp)"
trap 'rm -f "$TMP_TAR"' EXIT
if [ -n "${KH_BOOTSTRAP_BUNDLE_FILE:-}" ]; then
  cp "$KH_BOOTSTRAP_BUNDLE_FILE" "$TMP_TAR"
else
  curl -fsSL "$BUNDLE_URL" -o "$TMP_TAR"
fi
echo "$BUNDLE_SHA256  $TMP_TAR" | sha256sum -c - >/dev/null
say "bundle sha256 verified"
tar -xzf "$TMP_TAR" -C "$DEST"
say "bundle extracted: $DEST/vps-knighthand"

# --- 4. Report ---
say "user: $(id -un)  host: $(hostname)"
if [ "$DRY_RUN" != "1" ]; then
  say "ips: $(hostname -I 2>/dev/null || true)"
  say "public ip: $(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || echo unknown)"
fi
say "DONE — tell Bill: bootstrap done"
