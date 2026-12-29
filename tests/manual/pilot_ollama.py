import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

root = Path.home() / ".ollama/models"
manifest = next((root / "manifests/registry.ollama.ai/library").glob("mimo-v2.6/9b-q4_K_M"), None)
if not manifest:
    raise RuntimeError("Local model unavailable")
doc = json.loads(manifest.read_bytes())
assert all(
    (root / "blobs" / part["digest"].replace(":", "-")).stat().st_size == part["size"]
    for part in [doc["config"], *doc["layers"]]
)
print("local weights", sum(item["size"] for item in doc["layers"]) // 1024**2, flush=True)
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
binary = shutil.which("ollama")
url = f"http://127.0.0.1:{port}"


def serve(home):
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "PROGRAMFILES",
            "COMSPEC",
            "SYSTEMDRIVE",
            "NUMBER_OF_PROCESSORS",
        )
        if k in os.environ
    }
    env.update(
        OLLAMA_HOST=url,
        OLLAMA_NO_CLOUD="1",
        OLLAMA_MODELS=str(root),
        HOME=home,
        USERPROFILE=home,
        APPDATA=home,
        LOCALAPPDATA=home,
        OLLAMA_CONTEXT_LENGTH="4096",
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_KEEP_ALIVE="4m",
        TEMP=home,
        TMP=home,
        OLLAMA_NOHISTORY="1",
    )
    server = subprocess.Popen(
        [binary, "serve"],
        cwd=home,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            if server.poll() is not None:
                raise SystemExit("local service unavailable")
            try:
                api = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with api.open(url + "/api/version", timeout=1) as r:
                    print("ollama", json.load(r)["version"], flush=True)
                break
            except OSError:
                time.sleep(0.4)
        else:
            raise RuntimeError("local inference service unavailable")
        yield url
    finally:
        server.terminate()
        server.wait(10)
