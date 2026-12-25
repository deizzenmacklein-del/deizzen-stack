"""Terminal clipboard helpers with an explicit manual-copy fallback.

OSC 52 can request a copy from a terminal emulator, but SSH clients may block
it and SSH cannot confirm whether the local clipboard accepted the request.
"""
import base64
import os
import sys
import tempfile
from pathlib import Path

FALLBACK = Path("/tmp/deizzen-last-copy.txt")


def _save_fallback(value):
    """Atomically save the last copied value with owner-only permissions."""
    FALLBACK.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".deizzen-copy-", dir=str(FALLBACK.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, FALLBACK)
        os.chmod(FALLBACK, 0o600)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def copy_text(text):
    """Save text server-side and send an OSC 52 request only to a real TTY.

    Returns True if an OSC 52 sequence was written to a terminal. There is no
    protocol acknowledgement, so True does not guarantee the local app copied it.
    """
    value = str(text)
    _save_fallback(value)
    stream = sys.stdout
    try:
        if not stream.isatty():
            return False
        sequence = "\033]52;c;" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "\007"
        stream.write(sequence)
        stream.flush()
        return True
    except Exception:
        return False


def _read_key(prompt):
    """Read one key immediately in a TTY, without requiring Enter."""
    if not sys.stdin.isatty():
        return ""
    import termios
    import tty
    sys.stdout.write(prompt)
    sys.stdout.flush()
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        key = sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    sys.stdout.write("\n")
    sys.stdout.flush()
    return key.lower()


def prompt_copy(text, label="value"):
    """Offer one-key clipboard request, manual print, or skip."""
    value = str(text)
    try:
        if not sys.stdin.isatty():
            print(f"Interactive copy unavailable; select this {label} manually:")
            print(value)
            return "printed"
        choice = _read_key(f"{label}: press C to request copy, P to print, Enter to skip: ")
    except (EOFError, KeyboardInterrupt, OSError):
        return "skipped"

    if choice in ("1", "c", "copy", "y", "yes"):
        if copy_text(value):
            print("Clipboard request sent; this terminal app may block it.")
            print(f"If it did not copy, choose [2/P] next time or read the saved value on the VPS: {FALLBACK}")
            return "requested"
        print(f"This session has no interactive terminal clipboard. Saved on the VPS at: {FALLBACK}")
        print("Choose [2/P] or manually select the text below to copy on your device:")
        print(value)
        return "saved"
    if choice in ("2", "p", "print", "show"):
        print(f"Select and copy this {label} on your device:")
        print(value)
        return "printed"
    return "skipped"


def prompt_copy_full(text, label="receipt"):
    """P/C prompt where C copies the full text and P prints the full text.

    Use for account receipts so pressing C copies the complete receipt
    (not just a link) and pressing P prints the complete receipt.
    In non-interactive sessions the full text is printed for manual copy.
    """
    return prompt_copy(text, label=label)
