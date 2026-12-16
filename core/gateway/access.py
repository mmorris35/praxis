"""Who may ask the gateway, and what a caller should do when the gateway is down. Both are the vertical's data
(gateway.yaml), read once at startup (XOS P5a, design v1b B1: /api/chat is the Hearth seam).

server.api_key_file  optional. When set, /api/chat and /v1/chat/completions answer only callers sending
                     `Authorization: Bearer <key>`; the file must be a regular file (opened without following
                     links), owned by this user, mode 0600 or tighter, not empty, and named by an absolute path
                     (or ~), never inside the repo's relative paths. Anything else: the gateway refuses to start.
server.front_end     "hearth" marks a Hearth-only vertical: it must set api_key_file, so a copy of it can never
                     run open. A local_only vertical (privacy.py) must set it too (Rule K).
on_praxis_outage     continue | refuse (optional): served to callers so the Hearth hook can check its own copy."""
import hmac
import os
import stat
from pathlib import Path

from . import privacy

OUTAGE_VALUES = ("continue", "refuse")


class AccessError(RuntimeError):
    pass


def load_chat_key(cfg: dict) -> str | None:
    server = (cfg or {}).get("server") or {}
    raw = server.get("api_key_file")
    if server.get("front_end") == "hearth" and not raw:
        raise AccessError("server.front_end is hearth but server.api_key_file is not set: a Hearth-only vertical "
                          "never runs open; refused")
    if privacy.local_only(cfg) and not raw:
        raise AccessError("local_only is set but server.api_key_file is not set: a local-only vertical never runs "
                          "open; refused")
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        raise AccessError(f"server.api_key_file must be an absolute path (or ~): {raw!r}; refused")
    return read_secret_file(path, "server.api_key_file")


def read_secret_file(path, what: str) -> str:
    """THE way Praxis reads a secret from a file (the gateway's chat key, the MCP server's token): opened without
    following a link, then checked on the file actually opened (fstat): a regular file owned by this user, no
    group or other permissions, not empty. Anything else raises AccessError, naming `what` and the path."""
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise AccessError(f"{what} {path} does not exist; refused") from None
    except OSError as e:
        raise AccessError(f"{what} {path} can't be opened without following a link ({e.strerror}); refused") from None
    try:
        st = os.fstat(fd)  # the file actually opened, not the path checked earlier
        if not stat.S_ISREG(st.st_mode):
            raise AccessError(f"{what} {path} is not a regular file; refused")
        if st.st_uid != os.geteuid():
            raise AccessError(f"{what} {path} is not owned by this user; refused")
        if st.st_mode & 0o077:
            raise AccessError(f"{what} {path} is readable by group or others "
                              f"(mode {oct(st.st_mode & 0o777)}); chmod 600 it; refused")
        secret = os.read(fd, 4096).decode("utf-8", errors="strict").strip()
    finally:
        os.close(fd)
    if not secret:
        raise AccessError(f"{what} {path} is empty; refused")
    return secret


def outage_policy(cfg: dict) -> str | None:
    value = (cfg or {}).get("on_praxis_outage")
    if value is not None and value not in OUTAGE_VALUES:
        raise AccessError(f"on_praxis_outage must be one of {OUTAGE_VALUES}, got {value!r}; refused")
    return value


def bearer_ok(authorization: str | None, key: str) -> bool:
    """`Authorization: Bearer <key>`, compared in constant time."""
    scheme, _, given = (authorization or "").partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(given.strip().encode(), key.encode())
