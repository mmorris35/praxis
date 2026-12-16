"""What a vertical keeps private: request text in logs, the review file, and where the model runs (XOS P8 M5).
All gateway.yaml data, read once at startup; a bad value stops the gateway, by name.

log_request_text  true (default) or false. false: no log line carries request text; the injection and
                  refinement lines log the text's length only (Rule L).
review.enabled    true (default) or false. false: /api/correct answers 404 before anything is read or written,
                  so the review file is never written (Rule L).
local_only        false (default) or true. true: the model runs on this machine. llm.provider must be
                  openai_compat, and llm.base_url (and llm.tokenize_url, when set) must be an http(s) URL whose
                  host is a loopback IP address; a host name is refused, since a name can resolve anywhere.
                  Every model call checks it (llm.complete), and the gateway checks it at startup. A local-only
                  vertical must also set server.api_key_file (Rule K, access.load_chat_key): it never runs open.
"""
import ipaddress
from urllib.parse import urlsplit


class PrivacyError(RuntimeError):
    pass


def _flag(value, name: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise PrivacyError(f"{name} must be true or false, got {value!r}; refused")
    return value


def log_request_text(cfg: dict) -> bool:
    return _flag((cfg or {}).get("log_request_text"), "log_request_text", True)


def review_enabled(cfg: dict) -> bool:
    return _flag(((cfg or {}).get("review") or {}).get("enabled"), "review.enabled", True)


def local_only(cfg: dict) -> bool:
    return _flag((cfg or {}).get("local_only"), "local_only", False)


def logged_text(text: str, keep: bool, chars: int) -> str:
    """The request text as a log line may carry it: its first `chars` characters, or (keep false) its length only.
    No hash: a short question's hash is found by hashing guesses."""
    return text[:chars] if keep else f"<{len(text)} chars>"


def _loopback(url) -> bool:
    try:
        parts = urlsplit(str(url))
        return parts.scheme in ("http", "https") and ipaddress.ip_address(parts.hostname or "").is_loopback
    except ValueError:
        return False


def check_local_only(cfg: dict) -> None:
    """Raises PrivacyError, naming the setting, when a local-only vertical's model could run off this machine."""
    if not local_only(cfg):
        return
    llm = (cfg or {}).get("llm") or {}
    if llm.get("provider") != "openai_compat":
        raise PrivacyError(f"local_only is set, so llm.provider must be openai_compat (a model on this machine), "
                           f"not {llm.get('provider')!r}; refused")
    for key in ("base_url", "tokenize_url"):
        url = llm.get(key)
        if (url or key == "base_url") and not _loopback(url):
            raise PrivacyError(f"local_only is set, so llm.{key} must be http(s) on a loopback IP address "
                               f"(127.0.0.1 or ::1), not {url!r}; refused")
