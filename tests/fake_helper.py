"""A stand-in for cross_pc_ssh.py in runner tests. Behaviour comes from FAKE_HELPER_MODE."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

mode = os.environ.get("FAKE_HELPER_MODE", "echo")
if mode == "echo":
    print(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "peer_env": os.environ.get("CROSS_PC_SSH_PEER")}))
    print("to stderr", file=sys.stderr)
    sys.exit(int(os.environ.get("FAKE_HELPER_EXIT", "0")))
if mode == "flood":
    sys.stdout.write("x" * 1_000_000)
    sys.stdout.flush()
    sys.exit(0)
if mode == "unicode":
    sys.stdout.write("caf\u00e9 \u2713\n")
    sys.exit(0)
if mode == "hang":
    # Start a grandchild that keeps touching a file, like ssh would keep running, then hang.
    beat = Path(os.environ["FAKE_HELPER_BEAT"])
    code = (
        f"import pathlib,time\np=pathlib.Path({str(beat)!r})\n"
        "while True:\n p.write_text(str(time.time()))\n time.sleep(0.1)\n"
    )
    subprocess.Popen([sys.executable, "-c", code])
    time.sleep(600)
