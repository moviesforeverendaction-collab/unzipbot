"""Callback payloads, encoded as `action:value` (well under Telegram's 64-byte cap)."""


def make_callback(action: str, value: str = "") -> str:
    return f"{action}:{value}" if value else action


def parse_callback(data: str) -> tuple[str, str]:
    """Return a callback action and value, or empty strings for bad input."""
    if not data or len(data.encode("utf-8")) > 64:
        return "", ""
    action, separator, value = data.partition(":")
    if not action or any(char.isspace() for char in action):
        return "", ""
    return action, value if separator else ""
