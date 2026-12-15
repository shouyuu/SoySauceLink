"""One exclusive lock on an open file, on macOS (flock) and Windows (msvcrt)."""
import sys

if sys.platform == "win32":
    import msvcrt

    LOCK_AT = 1 << 20           # a locked byte cannot be read by others: keep it away from the process id at 0

    def lock(f, wait=False):
        """Lock one byte of f. Raises OSError if someone else holds it and wait is False."""
        f.seek(LOCK_AT)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        finally:
            f.seek(0)
else:
    import fcntl

    def lock(f, wait=False):
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
