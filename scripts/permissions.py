#!/usr/bin/env python3
"""Shows what a server and its dependencies may do, and whether the program fits that.

usage: permissions.py DIR [PROGRAM] [--only Clock,Stdio,...] [--nothing PROGRAM]

DIR holds `package.blood`, and `package.lock` from `blood pkg lock`. What the lock says is what the compiler holds each
package from outside to. The server's own code has no such list: it may use what its `main` provides, so that is shown.

With PROGRAM, compares both with the functions of the system that the program imports. An import that no permission
explains is an error, and with --only so is any permission that is not listed. This is a second look and no proof: an
import says what a program could call, and `dlsym`, system calls of its own or C code can get around it.
"""

import argparse
import os
import pathlib
import re
import subprocess
import sys

IMPORTS = {
    "Net": "socket socketpair connect bind listen accept accept4 getaddrinfo getnameinfo gethostbyname res_query sendto recvfrom sendmsg recvmsg",
    "Process": "fork vfork posix_spawn posix_spawnp execv execve execvp execvpe fexecve system popen waitpid wait4 waitid kill killpg",
    "Fs": "open openat open64 openat64 creat fopen opendir fdopendir unlink unlinkat rename renameat renamex_np mkdir mkdirat rmdir symlink link truncate chmod chown",
}
KIND = {name: cap for cap, names in IMPORTS.items() for name in names.split()}
# What Blood's runtime imports for every program, even one that may do nothing. `open` puts `/dev/null` in the place of
# a standard stream that is closed, and on Linux reads `/proc/self`. `kill` tells the program itself that the window may
# have changed while it was suspended. A use of the same functions by a package is hidden by this. `--nothing` finds out
# what it is for the Blood at hand.
RUNTIME = {"open", "kill"}
# What each layer of the system gives. `Host` is all of them.
LAYERS = {
    "Net": "Net", "Unix": "Net", "Dns": "Net", "Fs": "Fs", "TlsRoots": "Fs", "Process": "Process", "Signals": "Process",
    "Env": "Env", "Tty": "Tty", "Stdio": "Stdio", "Clock": "Clock", "Random": "Random",
}
EVERYTHING = set(LAYERS.values()) | {"Scheduler"}


def without_comments(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))


def listed(text):
    return set(re.findall(r"\.(\w+)", text))


def dependencies(lock):
    """Name and permissions of each package in the lock."""
    for block in re.findall(r"LockedDep \{(.*?)\n    \}", lock, re.S):
        caps = re.search(r"\bcaps: \[(.*?)\]", block)
        yield re.search(r'name: "(.*?)"', block)[1], listed(caps[1]) if caps else set()


def provider_lists(text):
    """Ignore literals and line comments, then balance braces inside layer arguments."""
    code = re.sub(r'//[^\n]*|r(#+)".*?"\1|"(?:\\.|[^"\\])*"', " ", text, flags=re.S)
    depth = 0
    for token in re.finditer(r"\bprovide\s*\{|[{}]", code):
        if not depth:
            if token[0].startswith("provide"):
                start = token.end()
                depth = 1
        elif token[0] == "}":
            depth -= 1
            if not depth:
                yield code[start:token.start()]
        else:
            depth += 1
    if depth:
        raise ValueError("incomplete provider list")


def provided(directory):
    """What the server's own code provides, wherever it does."""
    found = set()
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in (".blood", ".git") and not (d == "build" and pathlib.Path(root) == directory)]
        for name in files:
            if not name.endswith(".blood") or name.endswith("_tests.blood") or name in ("package.blood", "workspace.blood"):
                continue
            for layers in provider_lists((pathlib.Path(root) / name).read_text()):
                if re.search(r"\bstd\.sys\.Host\b", layers):
                    return EVERYTHING
                for system, live in re.findall(r"std\.sys\.(?:System(\w+)|(\w+)\.Live)", layers):
                    found.add(LAYERS.get(system or live, system or live))
                if "std.tasks." in layers:
                    found.add("Scheduler")
    return found


def imported(program):
    dynamic = [] if sys.platform == "darwin" else ["-D"]
    out = subprocess.run(["nm", *dynamic, "-u", program], capture_output=True, text=True, check=True).stdout
    names = [line.split()[-1].split("@")[0] for line in out.splitlines() if line.strip()]
    return {n[1:] if sys.platform == "darwin" else n for n in names}


def show(caps):
    return " ".join(sorted(caps)) or "nothing"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=pathlib.Path)
    parser.add_argument("program", nargs="?")
    parser.add_argument("--only")
    parser.add_argument("--nothing", help="a program that does nothing, built with the same Blood")
    args = parser.parse_args()
    if not all((args.directory / name).is_file() for name in ("package.blood", "package.lock")):
        parser.error("pass a package directory with package.blood and package.lock after running blood pkg lock")

    manifest = without_comments((args.directory / "package.blood").read_text())
    own = provided(args.directory)
    rows = [("this server's own code", own)] + sorted(dependencies((args.directory / "package.lock").read_text()))
    wide = max(len(name) for name, _ in rows)
    for name, caps in rows:
        print(f"{name:<{wide}}  {show(caps)}")
    c_code = "allow_ffi: true" in manifest or re.search(r"\bffi:", manifest)
    if c_code:
        print("C code is allowed, and may do anything.")

    wrong = []
    allowed = set().union(*(caps for _, caps in rows))
    if args.only is not None:
        extra = allowed - set(filter(None, args.only.split(",")))
        if extra:
            wrong.append(f"more than expected is allowed: {show(extra)}")
    if args.program:
        names = imported(args.program)
        runtime = imported(args.nothing) if args.nothing else RUNTIME
        print("\nThe program imports, from the system:")
        for cap in IMPORTS:
            these = sorted(n for n in names if KIND.get(n) == cap)
            print(f"  {cap:<8} {' '.join(n + ' (the runtime)' * (n in runtime) for n in these) or 'nothing'}")
            extra = [n for n in these if n not in runtime]
            if extra and cap not in allowed and not c_code:
                wrong.append(f"nobody may use {cap}, but the program imports {' '.join(extra)}")
        around = sorted(names & {"dlsym", "syscall"})
        if around:
            print(f"  Every Blood program also imports {' and '.join(around)}, which could reach more than this shows.")
    for w in wrong:
        print(f"FAIL {w}")
    sys.exit(1 if wrong else 0)


main()
