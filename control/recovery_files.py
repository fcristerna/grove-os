"""Bounded private-file checks and durable, exclusive publication on Darwin."""

import ctypes
import hashlib
import os
from pathlib import Path
import stat

import runtime


signature = runtime.Runtime._metadata_signature
require = runtime.require


def file_signature(path):
    path = Path(path)
    runtime.directory(path.parent, private=True)
    value = path.lstat()
    require(
        stat.S_ISREG(value.st_mode)
        and value.st_uid == os.getuid()
        and value.st_nlink == 1
        and stat.S_IMODE(value.st_mode) == 0o600,
        'recovery_file_custody',
    )
    return signature(value)


def hash_file(path, cap, *, sync=False):
    path = Path(path)
    before = file_signature(path)
    size = before[5]
    require(size <= cap, 'recovery_file_bound')
    digest = hashlib.sha256()
    remaining = size
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        require(before == signature(os.fstat(stream.fileno())), 'recovery_file_replaced')
        while remaining:
            block = stream.read(min(remaining, 1048576))
            require(bool(block), 'recovery_file_truncated')
            digest.update(block)
            remaining -= len(block)
        require(
            not stream.read(1) and before == signature(os.fstat(stream.fileno())),
            'recovery_file_changed',
        )
        if sync:
            os.fsync(stream.fileno())
    require(before == file_signature(path), 'recovery_file_replaced')
    return digest.hexdigest(), before


def sync_dir(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def rename_exclusive(source, target):
    source, target = Path(source), Path(target)
    left = runtime.directory(source.parent, private=True)
    right = runtime.directory(target.parent, private=True)
    require(left.st_dev == right.st_dev, 'recovery_publication_volume')
    # Darwin RENAME_EXCL is 0x00000004. Plain os.rename could replace an empty
    # directory created by another restore between validation and publication.
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(os.fsencode(source), os.fsencode(target), 4):
        raise OSError(ctypes.get_errno(), 'recovery_exclusive_publication', str(target))
    sync_dir(target.parent)
    if source.parent != target.parent:
        sync_dir(source.parent)
