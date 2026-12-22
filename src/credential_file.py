"""Local RTF settings. Credential values stay out of command arguments and diagnostics."""

import os
import stat
import subprocess
import tempfile
from pathlib import Path

from brokers import FIELDS
from markets import Problem, credential_line, read_fields, read_credential_text

LABELS = {
    "alpacakeyid": "Alpaca Key ID",
    "alpacasecretkey": "Alpaca Secret Key",
}


def version(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        raise Problem("Use a local credentials.rtf file owned by your account.")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def write_credentials(path, expected, provider=None, values=None, drop_empty=()):
    """Fill missing labels or replace only one verified pair. Preserve unrelated lines."""
    conflict = "Credentials changed while connecting. Review credentials.rtf and try again."
    if version(path) != expected:
        raise Problem(conflict)
    updates = {}
    if provider is not None:
        if (
            provider not in FIELDS
            or not values
            or len(values) != 2
            or any(not v or v.splitlines() != [v] for v in values)
        ):
            raise Problem("Both broker fields are required.")
        updates = dict(zip(FIELDS[provider], values))
    original = read_credential_text(path) if expected else ""
    lines = [line for line in original.splitlines() if credential_line(line) not in drop_empty]
    seen = set()
    for n, line in enumerate(lines):
        key, _ = credential_line(line)
        if key in updates:
            lines[n] = LABELS[key] + " = " + updates[key]
        seen.add(key)
    for key, label in LABELS.items():
        if key not in seen:
            lines.append(label + " = " + updates.get(key, ""))
    text = "\n".join(lines) + "\n"
    if text == original:
        return
    tmp = None
    try:
        raw = subprocess.check_output(
            [
                "/usr/bin/textutil",
                "-convert",
                "rtf",
                "-format",
                "txt",
                "-inputencoding",
                "UTF-8",
                "-stdin",
                "-stdout",
            ],
            input=text.encode(),
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix="credentials-", suffix=".rtf", delete=False
        ) as f:
            tmp = Path(f.name)
            os.fchmod(f.fileno(), 0o600)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if read_credential_text(tmp).splitlines() != lines:
            raise Problem("Could not verify the credentials document. The original is unchanged.")
        saved = read_fields(tmp)
        if any(saved.get(k) != v for k, v in updates.items()):
            raise Problem("Could not verify both saved fields. The original is unchanged.")
        if version(path) != expected:
            raise Problem(conflict)
        os.replace(tmp, path)
        tmp = None
    except (OSError, subprocess.SubprocessError):
        raise Problem("Could not save credentials.rtf. Check local file permissions.") from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
