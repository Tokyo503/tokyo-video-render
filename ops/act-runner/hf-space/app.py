"""Tokyo 503 backup runner on a free Gradio Space (2026-12-17; Docker Spaces are paid, Gradio is free).

At start: installs act + a current Node LTS into ~/bin (checksums verified), clones the fleet repo, writes the Space
secrets to the files act reads, then runs ops/act-runner/runner.py in the background as the BACKUP (it only takes
queue rows the Oracle primary left for 3 minutes). The page shows the runner's stage and its run / done lines only. Space variable ACT_MIN_AGE=0 makes this Space the
primary (no Oracle); the default 180 keeps it the backup.
Nothing runs until Supabase clock_config act_runner = '1'.
"""
import hashlib, os, platform, shutil, subprocess, tarfile, threading, time, urllib.request

import gradio as gr

ACT_VERSION = "0.2.99"
NODE_VERSION = "v26.13.1"
NODE_SHA256 = {"x64": "5c063e46bab0fbc1c17cc445d7ff129cbdcd0471be6ed83b6ab864f8143bc864",
               "arm64": "89e1853138db51e8b82d3e98ba9c0d3f2956a28e5e55ea1b7e12d25aae92d5dd"}
HOME = os.path.expanduser("~")
BIN = os.path.join(HOME, "bin")
REPO = os.path.join(HOME, "repo")
LOG = os.path.join(HOME, "runner.log")
ARCH = {"x86_64": ("x86_64", "x64"), "aarch64": ("arm64", "arm64")}[platform.machine()]
status = {"stage": "starting"}


def fetch(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "tokyo-act-backup"})
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def verified(url, sums_url, name, dest):
    """Download url to dest and check its sha256 against the release's checksum list."""
    fetch(url, dest)
    sums = os.path.join(HOME, ".sums")
    fetch(sums_url, sums)
    want = [l.split()[0] for l in open(sums) if l.strip().endswith(name)]
    got = hashlib.sha256(open(dest, "rb").read()).hexdigest()
    if not want or want[0] != got:
        raise RuntimeError("checksum mismatch for %s" % name)


def install():
    os.makedirs(BIN, exist_ok=True)
    if not os.path.exists(os.path.join(BIN, "act")):
        name = "act_Linux_%s.tar.gz" % ARCH[0]
        base = "https://github.com/nektos/act/releases/download/v%s/" % ACT_VERSION
        tgz = os.path.join(HOME, name)
        verified(base + name, base + "checksums.txt", name, tgz)
        with tarfile.open(tgz) as t:
            t.extract("act", BIN, filter="data")
        os.remove(tgz)
    if not os.path.exists(os.path.join(BIN, "node")):
        name = "node-%s-linux-%s.tar.xz" % (NODE_VERSION, ARCH[1])
        base = "https://nodejs.org/dist/%s/" % NODE_VERSION
        txz = os.path.join(HOME, name)
        fetch(base + name, txz)
        if hashlib.sha256(open(txz, "rb").read()).hexdigest() != NODE_SHA256[ARCH[1]]:
            raise RuntimeError("checksum mismatch for %s" % name)
        with tarfile.open(txz) as t:
            t.extractall(HOME, filter="data")
        os.remove(txz)
        os.symlink(os.path.join(HOME, name[:-7], "bin", "node"), os.path.join(BIN, "node"))
    if not os.path.isdir(os.path.join(REPO, ".git")):
        subprocess.run(["git", "clone", "-q", "--depth", "1", "https://github.com/Tokyo503/tokyo-video-render.git", REPO],
                       check=True)
    shutil.copy(os.path.join(REPO, "ops/act-runner/sudo-shim"), os.path.join(BIN, "sudo"))
    os.chmod(os.path.join(BIN, "sudo"), 0o755)


def run():
    try:
        status["stage"] = "installing act + node"
        install()
        env = dict(os.environ, PATH=BIN + ":" + os.environ.get("PATH", ""), PIP_BREAK_SYSTEM_PACKAGES="1",
                   ACT_HOST="hf", ACT_MIN_AGE=os.environ.get("ACT_MIN_AGE", "180"),
                   ACT_MAX_PARALLEL=os.environ.get("ACT_MAX_PARALLEL", "2"), ACT_REPO_DIR=REPO,
                   ACT_SECRET_FILE=os.path.join(HOME, ".tokyo-act/secrets.env"),
                   ACT_VAR_FILE=os.path.join(HOME, ".tokyo-act/vars.env"),
                   ACT_WORK_DIR=os.path.join(HOME, "work"), ACT_BIN=os.path.join(BIN, "act"))
        while True:   # keep the runner alive; it restarts itself after a crash
            status["stage"] = "running"
            with open(LOG, "a") as lf:
                subprocess.run(["python3", os.path.join(REPO, "ops/act-runner/runner.py"), "--from-env"],
                               env=env, stdout=lf, stderr=subprocess.STDOUT)
            status["stage"] = "runner exited, restarting in 30 s"
            time.sleep(30)
    except Exception as e:
        status["stage"] = "setup failed: %s" % e


SAFE = ("started:", "switch is", "run #", "done #")   # the page shows only these lines (no errors, paths or URLs)


def view():
    lines = open(LOG, errors="replace").readlines() if os.path.exists(LOG) else []
    tail = [l for l in lines if any(k in l for k in SAFE)][-30:]
    return "stage: %s\n\n%s" % (status["stage"], "".join(tail))


try:   # ZeroGPU hardware refuses to start without one @spaces.GPU function; CPU basic has no `spaces` module
    import spaces

    @spaces.GPU
    def _zerogpu_placeholder():
        return "unused"
except ImportError:
    pass

threading.Thread(target=run, daemon=True).start()
with gr.Blocks(title="tokyo-act-backup") as demo:
    out = gr.Textbox(label="backup runner", lines=30, value=view)
    gr.Button("refresh").click(view, outputs=out)
demo.launch()
