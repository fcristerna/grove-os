"""Bind a sandboxed Python actor's lifetime to the capture controller."""

import fcntl
import os
from pathlib import Path
from runpy import run_path
import stat
import sys
import threading

ENTRYPOINTS = ('local_leaf.py', 'backup_leaf.py', 'restore_leaf.py', 'restore_check_leaf.py')


def watch_parent(fd_text):
    fd = int(fd_text)
    if (
        fd < 3
        or not stat.S_ISFIFO(os.fstat(fd).st_mode)
        or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
    ):
        raise ValueError('actor_supervision_read_pipe_required')
    os.set_inheritable(fd, False)
    os.set_blocking(fd, False)
    try:
        os.read(fd, 1)
    except BlockingIOError:
        os.set_blocking(fd, True)
    else:
        os._exit(os.EX_TEMPFAIL)

    def wait_for_parent():
        try:
            os.read(fd, 1)
        finally:
            os._exit(os.EX_TEMPFAIL)

    threading.Thread(target=wait_for_parent, name='controller-pipe', daemon=True).start()


if __name__ == '__main__':
    descriptor, entrypoint = sys.argv[1:3]
    if entrypoint not in ENTRYPOINTS:
        raise ValueError('actor_supervision_entrypoint')
    watch_parent(descriptor)
    entry = Path(__file__).resolve().with_name(entrypoint)
    sys.argv = [str(entry), *sys.argv[3:]]
    run_path(str(entry), run_name='__main__')
