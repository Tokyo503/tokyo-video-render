# Tokyo 503 free cloud runner - BACKUP (Hugging Face Space, Docker SDK, free CPU: 2 vCPU / 16 GB). 2026-12-17.
# Create a PRIVATE Space with the Docker SDK, upload this Dockerfile and README.md, and add every repository secret
# (and variable) as a Space secret. Nothing runs until Supabase clock_config act_runner = '1'.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq git curl ca-certificates jq python3 python3-pip python3-yaml nodejs \
      golang-go gh ffmpeg xvfb libgl1 libgl1-mesa-dri libegl1 libglx-mesa0 fonts-noto-core fonts-dejavu-core >/dev/null \
    && rm -rf /var/lib/apt/lists/*
RUN GOTOOLCHAIN=auto GOBIN=/usr/local/bin GOPATH=/tmp/go go install github.com/nektos/act@v0.2.99 && rm -rf /tmp/go /root/.cache
RUN userdel -r ubuntu 2>/dev/null; useradd -m -u 1000 user
USER 1000
ENV HOME=/home/user \
    PATH=/home/user/bin:/usr/local/bin:/usr/bin:/bin \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    ACT_HOST=hf \
    ACT_MIN_AGE=180 \
    ACT_MAX_PARALLEL=2 \
    ACT_HTTP_PORT=7860 \
    ACT_REPO_DIR=/home/user/repo \
    ACT_SECRET_FILE=/home/user/.tokyo-act/secrets.env \
    ACT_VAR_FILE=/home/user/.tokyo-act/vars.env \
    ACT_WORK_DIR=/home/user/work
WORKDIR /home/user
RUN git clone -q --depth 1 https://github.com/Tokyo503/tokyo-video-render.git repo \
    && mkdir -p bin && cp repo/ops/act-runner/sudo-shim bin/sudo && chmod 755 bin/sudo
EXPOSE 7860
CMD ["sh", "-c", "git -C repo pull -q --ff-only; exec python3 repo/ops/act-runner/runner.py --from-env"]
