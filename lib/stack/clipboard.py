"""OSC 52 clipboard support without external clipboard dependencies."""
import base64
import sys
from pathlib import Path

FALLBACK = Path("/tmp/deizzen-last-copy.txt")


def copy_text(text):
    value = str(text)
    FALLBACK.write_text(value, encoding="utf-8")
    sequence = "\033]52;c;" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "\007"
    stream = sys.stdout
    try:
        stream.write(sequence)
        stream.flush()
    except Exception:
        try:
            with open("/dev/tty", "w", encoding="utf-8") as tty:
                tty.write(sequence)
                tty.flush()
        except OSError:
            pass
    return True
