#!/usr/bin/env bash
# Tokyo 503 - free self-hosted GitHub Actions runner (2026-12-15).
#
# Why: the private repo used up GitHub's 2,000 free Actions minutes on 2026-12-09 with a $0 budget, and every run
# since has ended in startup_failure. A self-hosted runner has no minute limit. Run this ONCE on a fresh Ubuntu 22.04/24.04
# VM (Oracle Cloud Always Free Ampere A1 works: arm64, up to 4 OCPU / 24 GB) as root:
#
#   sudo bash setup.sh <REGISTRATION_TOKEN> [instances]
#
# <REGISTRATION_TOKEN>: GitHub -> Tokyo503/tokyo-video-render -> Settings -> Actions -> Runners -> New self-hosted runner
# (the token after --token; it expires in 1 hour and is never stored by this script). [instances] = parallel runners
# (default 3: the fleet starts 4 renders at once). Then set the repository variable RUNNER=self-hosted; delete it to go
# back to GitHub-hosted runners. Only for a PRIVATE repository: a public repo must never run on a self-hosted runner.
set -euo pipefail
TOKEN="${1:?registration token required}"; N="${2:-3}"
REPO_URL="https://github.com/Tokyo503/tokyo-video-render"
USER_NAME=ghrunner

case "$(uname -m)" in x86_64) ARCH=x64 ;; aarch64|arm64) ARCH=arm64 ;; *) echo "unsupported arch $(uname -m)"; exit 1 ;; esac

# What the workflows expect from a GitHub-hosted image (the render step installs ffmpeg itself with sudo apt-get).
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl jq git unzip ca-certificates python3 python3-pip python3-venv ffmpeg fonts-noto-core \
  fonts-dejavu-core build-essential >/dev/null
if ! command -v gh >/dev/null; then
  curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/githubcli-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
    > /etc/apt/sources.list.d/github-cli.list
  apt-get update -qq && apt-get install -y -qq gh >/dev/null
fi

# A dedicated user; workflows call `sudo apt-get`, so it gets passwordless sudo (the VM is dedicated to the runner).
id "$USER_NAME" >/dev/null 2>&1 || useradd -m -s /bin/bash "$USER_NAME"
echo "$USER_NAME ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-ghrunner && chmod 440 /etc/sudoers.d/90-ghrunner

# Latest runner release, checked against the SHA-256 GitHub prints in the release notes.
REL=$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest)
VER=$(echo "$REL" | jq -r .tag_name | sed 's/^v//')
PKG="actions-runner-linux-${ARCH}-${VER}.tar.gz"
SHA=$(echo "$REL" | jq -r .body | grep -oE "<!-- BEGIN SHA linux-${ARCH} -->[0-9a-f]{64}" | grep -oE "[0-9a-f]{64}" || true)
curl -fsSL -o "/tmp/$PKG" "https://github.com/actions/runner/releases/download/v${VER}/${PKG}"
if [ -n "$SHA" ]; then echo "$SHA  /tmp/$PKG" | sha256sum -c -; else echo "WARNING: no checksum found in the release notes"; fi

for i in $(seq 1 "$N"); do
  DIR="/home/$USER_NAME/runner-$i"
  if [ -f "$DIR/.runner" ]; then echo "runner-$i already configured"; continue; fi
  mkdir -p "$DIR" && tar -xzf "/tmp/$PKG" -C "$DIR" && chown -R "$USER_NAME:$USER_NAME" "$DIR"
  sudo -u "$USER_NAME" "$DIR/config.sh" --unattended --url "$REPO_URL" --token "$TOKEN" \
    --name "$(hostname)-$i" --labels self-hosted,tokyo503 --work _work --replace
  (cd "$DIR" && ./svc.sh install "$USER_NAME" && ./svc.sh start)
done
rm -f "/tmp/$PKG"
echo "done: $N runner(s) online. Now set the repository variable RUNNER=self-hosted."
