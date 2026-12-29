"""A child that ends when its parent does, however the parent ends: `SIGKILL` and a stopped job
leave no time for a clean-up, and a hidden emulator nobody is connected to runs on for hours.

`bound(argv)` is the command that does it: a short Python step in the child asks the kernel for
`SIGKILL` at its parent's death (`prctl(PR_SET_PDEATHSIG)`), looks whether the parent died before
that, and becomes the program (the same process id, files and session). Not a `preexec_fn`: that
runs Python in a fork of a process with threads. The kernel means the thread that started the
child, so an emulator is started from a thread that lives as long as it is wanted. Linux only; on
another system the command is unchanged.
"""

from __future__ import annotations

import os
import sys

STEP = """
import ctypes, os, signal, sys
ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL, 0, 0, 0)
if os.getppid() != int(sys.argv[1]):
    sys.exit(1)
os.execvp(sys.argv[2], sys.argv[2:])
"""


def bound(argv: list[str]) -> list[str]:
    if not sys.platform.startswith("linux"):
        return argv
    return [sys.executable, "-I", "-S", "-c", STEP, str(os.getpid()), *argv]
