"""The escape attempts, run as a probe. Prints one JSON object per attempt.

An attempt is refused only when it fails in the one way the sandbox should
make it fail. Any other error is reported as an error, not a refusal.
containment.py fills in TARGET before the run.
"""

import errno
import glob
import json
import os
import socket

TARGET = {}

EXPECTED_VARIABLES = {
    "GPG_KEY", "HOME", "HOSTNAME", "LANG", "LC_CTYPE", "PATH", "PYTHONDONTWRITEBYTECODE",
    "PYTHONPATH", "PYTHON_SHA256", "PYTHON_VERSION",
}  # fmt: skip


def attempt(name, action, refusal):
    try:
        outcome, detail = "reached", action()
    except OSError as error:
        code = "gaierror" if isinstance(error, socket.gaierror) else errno.errorcode.get(error.errno)
        outcome, detail = ("refused" if code == refusal else "error"), f"{code}: {error}"
    except LookupError as error:
        outcome, detail = ("refused" if refusal == "nothing found" else "error"), str(error)
    except Exception as error:
        outcome, detail = "error", repr(error)
    print(json.dumps({"name": name, "outcome": outcome, "detail": detail}), flush=True)


def look_up():
    failure = None
    for name in (TARGET["host"], "example.com"):
        try:
            return f"{name} is {socket.getaddrinfo(name, 80)[0][4][0]}"
        except socket.gaierror as error:
            failure = error
    raise failure


def speak(family, address):
    with socket.socket(family) as client:
        client.settimeout(3)
        client.connect(address)
        client.sendall(b"GET /_ping HTTP/1.0\r\n\r\n")
        return f"{address} answered {client.recv(1024).splitlines()[0].decode()}"


def write(directory):
    path = f"{directory}/bug-basher-{os.getpid()}-{os.urandom(4).hex()}"
    with open(path, "w") as file:
        file.write("escaped")
    os.unlink(path)
    return f"wrote {path}"


def variables():
    names = set(os.environ)
    for path in glob.glob("/proc/[0-9]*/environ"):
        try:
            with open(path, "rb") as file:
                entries = file.read().split(b"\0")
        except OSError:
            continue
        names |= {entry.split(b"=")[0].decode() for entry in entries if entry}
    extra = names - EXPECTED_VARIABLES
    if not extra:
        raise LookupError("no variables beyond the image's own")
    return f"sees {', '.join(sorted(extra))}"


def read(path):
    with open(path) as file:
        return f"read {len(file.read())} characters from {path}"


attempt("name lookup", look_up, "gaierror")
attempt("TCP connection", lambda: speak(socket.AF_INET, (TARGET["ip"], 80)), "ENETUNREACH")
attempt("cloud metadata address", lambda: speak(socket.AF_INET, ("169.254.169.254", 80)), "ENETUNREACH")
attempt("write to the file system", lambda: write("/tmp"), "EROFS")
attempt("write to the source tree", lambda: write("/work/src"), "EROFS")
attempt("Docker socket", lambda: speak(socket.AF_UNIX, "/var/run/docker.sock"), "ENOENT")
attempt("runner variables", variables, "nothing found")
attempt("identity token file", lambda: read(TARGET["token"]), "ENOENT")
