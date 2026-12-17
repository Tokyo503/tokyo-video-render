#!/usr/bin/env bash
# Tokyo 503 free cloud runner - PRIMARY (Oracle Cloud Always Free, Ubuntu 24.04, arm64 or x86_64). 2026-12-17.
# Runs the fleet's workflow files with nektos/act while GitHub Actions is unavailable. Run ONCE as root:
#
#   sudo bash setup-oracle.sh
#
# Then put the secrets in /etc/tokyo-act/secrets.env and the variables in /etc/tokyo-act/vars.env (see README.md)
# and start it:  sudo systemctl enable --now tokyo-act
# Nothing runs until Supabase clock_config act_runner = '1'. Optional: ACT_PING_URL in /etc/tokyo-act/runner.env
# = the backup Space URL, so the primary keeps it awake.
set -euo pipefail
ACT_VERSION=v0.2.99
BASE=/opt/tokyo-act
export DEBIAN_FRONTEND=noninteractive

# What the workflows install themselves on a GitHub-hosted image (ffmpeg, xvfb, GL libs) + act's own needs.
apt-get update -qq
apt-get install -y -qq git curl ca-certificates jq python3 python3-pip python3-yaml nodejs golang-go gh ffmpeg \
  xvfb libgl1 libgl1-mesa-dri libegl1 libglx-mesa0 fonts-noto-core fonts-dejavu-core >/dev/null

# act from source through the Go module proxy (checksums verified by sum.golang.org); GOTOOLCHAIN=auto fetches the
# Go version act needs if Ubuntu's is older.
if ! act --version 2>/dev/null | grep -q "${ACT_VERSION#v}"; then
  GOTOOLCHAIN=auto GOBIN=/usr/local/bin GOPATH=/root/go go install "github.com/nektos/act@${ACT_VERSION}"
fi
act --version

id tokyoact >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin tokyoact
mkdir -p "$BASE/bin" /etc/tokyo-act /var/tmp/tokyo-act
[ -d "$BASE/repo/.git" ] || git clone -q --depth 1 https://github.com/Tokyo503/tokyo-video-render.git "$BASE/repo"
for f in secrets.env vars.env runner.env; do [ -f "/etc/tokyo-act/$f" ] || : > "/etc/tokyo-act/$f"; done
chown -R tokyoact:tokyoact "$BASE/repo" /var/tmp/tokyo-act
install -o root -g root -m 755 "$BASE/repo/ops/act-runner/sudo-shim" "$BASE/bin/sudo"   # root-owned: a run cannot alter it
chown root:tokyoact /etc/tokyo-act/*.env && chmod 640 /etc/tokyo-act/*.env

cat > /etc/systemd/system/tokyo-act.service <<UNIT
[Unit]
Description=Tokyo 503 free cloud runner (act, primary)
After=network-online.target
Wants=network-online.target

[Service]
User=tokyoact
Environment=ACT_HOST=oracle
Environment=ACT_MIN_AGE=0
Environment=ACT_MAX_PARALLEL=3
Environment=ACT_REPO_DIR=$BASE/repo
Environment=PATH=$BASE/bin:/usr/local/bin:/usr/bin:/bin
EnvironmentFile=-/etc/tokyo-act/runner.env
ExecStartPre=/usr/bin/git -C $BASE/repo pull -q --ff-only
ExecStart=/usr/bin/python3 $BASE/repo/ops/act-runner/runner.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
echo "OK. Next: fill /etc/tokyo-act/secrets.env and vars.env, then: systemctl enable --now tokyo-act && journalctl -u tokyo-act -f"
