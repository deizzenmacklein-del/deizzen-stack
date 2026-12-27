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
    """One-key DEIZZEN copy prompt: C copies, P prints + copies, Enter skips.

    Both C and P copy automatically (OSC 52 to a real TTY, plus the
    owner-only fallback file on the VPS). P additionally prints the
    full text on screen so it can also be selected manually.
    """
    value = str(text)
    try:
        if not sys.stdin.isatty():
            print(f"📋 {label} — here you go, copy it anytime:")
            print(value)
            print(f"💾 A copy is also saved on this VPS at {FALLBACK} for safekeeping.")
            return "printed"
        choice = _read_key(
            f"📋 {label}: press [C] to copy 📋  •  [P] to print + copy 📋  •  Enter to skip ⏩  → "
        )
    except (EOFError, KeyboardInterrupt, OSError):
        return "skipped"

    if choice in ("c", "copy", "1", "y", "yes"):
        copied = copy_text(value)
        if copied:
            print("🎉 Copied to your clipboard! Just paste it wherever you need it. 📋✨")
            print(f"💡 Tip: if your terminal blocked the copy, your {label} is safely saved at {FALLBACK} — or press [P] next time to see it on screen.")
            return "copied"
        print(f"💾 Saved safely on this VPS at {FALLBACK} — your terminal doesn't allow direct clipboard access here.")
        print("📋 Please select the text below and copy it on your device:")
        print(value)
        return "saved"
    if choice in ("p", "print", "show", "2"):
        copied = copy_text(value)
        if copied:
            print("🎉 Copied to your clipboard — and here it is on screen too, just in case! 📋📋")
        else:
            print("💾 Saved safely on this VPS too. Here it is on screen — select and copy it on your device: 📋")
        print(value)
        print(f"💡 Your {label} is also safely saved at {FALLBACK} whenever you need it again.")
        return "printed"
    return "skipped"


def prompt_copy_full(text, label="receipt"):
    """P/C prompt where C copies and P prints + copies the full text.

    Use for account receipts so pressing C copies the complete receipt
    (not just a link) and pressing P prints the complete receipt while
    also copying it automatically.
    In non-interactive sessions the full text is printed for manual copy.
    """
    return prompt_copy(text, label=label)


def prompt_link_receipt(link, receipt, label="account receipt"):
    """Xray receipt prompt: C copies ONLY the share link; R copies the receipt.

    The link is passed to copy_text exactly as given (one line, no borders,
    spaces or line breaks). The receipt is the borderless plain-text form.
    """
    link_value = str(link)
    receipt_value = str(receipt)
    try:
        if not sys.stdin.isatty():
            print(link_value)
            return "printed"
        choice = _read_key(
            f"📋 {label}: press [C] to copy the share link 🔗  •  "
            "[R] to copy the full receipt 📄  •  Enter to skip ⏩  → "
        )
    except (EOFError, KeyboardInterrupt, OSError):
        return "skipped"

    if choice in ("c", "copy", "1"):
        copied = copy_text(link_value)
        if copied:
            print("🎉 Share link copied to your clipboard! Paste it in your app. 📋✨")
            print(f"💡 If your terminal blocked the copy, the link is saved at {FALLBACK} and printed above.")
            return "copied"
        print(f"💾 Link saved at {FALLBACK} — your terminal cannot copy directly here.")
        print("📋 Select the share link printed above and copy it on your device:")
        print(link_value)
        return "saved"
    if choice in ("r", "receipt", "full", "f", "p", "print", "2"):
        copied = copy_text(receipt_value)
        if copied:
            print("🎉 Full receipt copied as plain text, without borders! 📋✨")
            print(f"💡 If your terminal blocked the copy, it is saved at {FALLBACK}.")
        else:
            print(f"💾 Receipt saved at {FALLBACK} — your terminal cannot copy directly here.")
            print("📋 Select the receipt below and copy it on your device:")
        if choice in ("p", "print") or not copied:
            print(receipt_value)
        return "copied_receipt" if copied else "saved_receipt"
    return "skipped"
