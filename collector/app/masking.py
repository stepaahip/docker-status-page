"""
Hiding secret-looking values before data leaves the collector.

Used for volume and network driver options (always) and for the environment
variables in `docker inspect` output (unless the owner allows showing them, see
COLLECTOR_INSPECT_SHOW_SECRETS). Matching is by name and deliberately broad
("key" also matches "KEYBOARD_LAYOUT"): hiding a harmless value is better than
showing a secret. It is a safety net, not a guarantee: a secret in a variable
with an innocent name (e.g. FOO=hunter2) is not recognised.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, Optional, Tuple

# Substrings of option or variable names whose values are hidden (compared in lower case)
SECRET_WORDS = ("password", "passwd", "pass", "secret", "token", "credential", "key", "auth", "private")
MASK = "***"

# Credentials inside a URL: scheme://user:password@host -> scheme://***@host
URL_CREDENTIALS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@")


def is_secret(name: str) -> bool:
    name = name.lower()
    return any(word in name for word in SECRET_WORDS)


def mask_options(options: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """
    Copy driver options, hiding secret-looking values:
    - whole value when the option name looks secret ({"password": "x"});
    - single "key=value" parts inside mount options ({"o": "user=a,password=x"}).
    """
    result: Dict[str, str] = {}
    for name, value in (options or {}).items():
        value = "" if value is None else str(value)
        if is_secret(name):
            result[name] = MASK
            continue
        parts = []
        for part in value.split(","):
            key, sep, _ = part.partition("=")
            parts.append(f"{key}={MASK}" if sep and is_secret(key) else part)
        result[name] = ",".join(parts)
    return result


def mask_env_entry(entry: str) -> Tuple[str, bool]:
    """
    One "NAME=value" entry of a container's environment. Returns the entry to
    show and whether anything was hidden.
    """
    name, sep, value = entry.partition("=")
    if not sep or value == "":
        return entry, False  # nothing to hide
    if is_secret(name):
        return f"{name}={MASK}", True
    masked_value = URL_CREDENTIALS_RE.sub(rf"\g<1>{MASK}@", value)
    return f"{name}={masked_value}", masked_value != value


def mask_container_inspect(data: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """
    Copy of `docker inspect` data of a container with secret-looking environment
    values (Config.Env) hidden. Returns the copy and the number of hidden values.
    """
    result = copy.deepcopy(data)
    config = result.get("Config")
    env = config.get("Env") if isinstance(config, dict) else None
    if not isinstance(env, list):
        return result, 0
    masked = 0
    new_env = []
    for entry in env:
        if isinstance(entry, str):
            entry, hidden = mask_env_entry(entry)
            masked += hidden
        new_env.append(entry)
    config["Env"] = new_env
    return result, masked
