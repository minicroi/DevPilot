"""Optional per-user DeepSeek key. Never part of the project workspace."""
import os
from pathlib import Path
import re
import stat
import tempfile

KEY_FILE = Path.home() / ".config" / "devpilot" / ".deepseek-key"


def validate(key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,512}", key):
        raise ValueError("请只粘贴完整的 API Key，不含空格、中文或换行。")
    return key


def load():
    try:
        fd = os.open(KEY_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, encoding="ascii") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("密钥文件权限异常，请删除后重新保存。")
        return validate(f.read(514).rstrip("\n"))


def save(key):
    validate(key)
    KEY_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=KEY_FILE.parent, prefix=".key-", delete=False) as f:
        try:
            os.fchmod(f.fileno(), 0o600)
            f.write(key.encode("ascii"))
            f.flush()
            os.replace(f.name, KEY_FILE)
        finally:
            Path(f.name).unlink(missing_ok=True)


def forget():
    KEY_FILE.unlink(missing_ok=True)
