#!/usr/bin/env python3
"""Claude Code status line.

Reads the status line JSON payload from stdin and prints one colorized line.
Never crashes: a segment that fails is skipped, and if nothing can be shown
it prints the model name or "Claude Code".
"""
import json
import os
import sys
import time

# Context color: yellow/red from these absolute token counts or these percentages
# of the window, whichever comes first (the percentages cover small windows).
# The window is the auto-compact window when Claude Code reports used_percentage,
# else context_window_size.
CTX_YELLOW = 200_000
CTX_RED = 350_000
CTX_PCT_YELLOW = 50
CTX_PCT_RED = 80
# used_percentage is an int, so the window it implies is off by up to 0.5/pct
# (±5% at 10%, ±50% at 1%). Below this pct, show the pct without the window.
CTX_MIN_EST_PCT = 10

# Rate-limit color: percent of the 5h / 7d quota used.
RL_YELLOW = 50
RL_RED = 80

# Claude Code's dark-theme colors, as 24-bit escapes.
CLAUDE = "\033[38;2;215;119;87m"  # brand orange
GREEN = "\033[38;2;78;186;101m"  # success
YELLOW = "\033[38;2;255;193;7m"  # warning
RED = "\033[38;2;255;107;128m"  # error
GRAY = "\033[38;2;153;153;153m"  # secondary text: separators only
RESET = "\033[0m"

SEP = f" {GRAY}│{RESET} "


def fmt_tokens(n):
    if n >= 999_500:  # anything lower would round to "1000k"
        return f"{n / 1e6:.1f}".removesuffix(".0") + "M"
    if n >= 1000:
        return f"{n / 1000:.0f}k"
    return f"{n:.0f}"  # n can be a float estimate


def threshold_color(value, yellow, red):
    if value >= red:
        return RED
    if value >= yellow:
        return YELLOW
    return ""


def segment_dir(data):
    """Directory the session was started in, with the home folder as ~."""
    ws = data.get("workspace") or {}
    path = ws.get("project_dir") or ws.get("current_dir") or data.get("cwd")
    if not path:
        return None
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def segment_model(data):
    model = data.get("model") or {}
    name = model.get("display_name") or model.get("id")
    if not name:
        return None
    text = f"{CLAUDE}{name}{RESET}"
    effort = (data.get("effort") or {}).get("level")
    return f"{text} {effort}" if effort else text


def segment_context(data):
    cw = data.get("context_window") or {}
    usage = cw.get("current_usage") or {}
    tokens = sum(
        usage.get(key) or 0
        for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    if not tokens:  # no API response yet, or just after /compact
        return None
    text = f"ctx {fmt_tokens(tokens)}"
    # used_percentage is of the auto-compact window (null early in a session),
    # so the window size it implies is an estimate.
    pct = cw.get("used_percentage")
    size = cw.get("context_window_size")
    if type(pct) in (int, float) and 1 <= pct < float("inf"):  # not bool, NaN, inf, < 1
        if pct >= CTX_MIN_EST_PCT:
            text += f"/~{fmt_tokens(tokens * 100 / pct)}"
        text += f" ({pct:.0f}%)"
    elif size:
        pct = tokens * 100 / size
        text += f"/{fmt_tokens(size)} ({tokens / size:.0%})"
    else:
        pct = 0
    if tokens >= CTX_RED or pct >= CTX_PCT_RED:
        color = RED
    elif tokens >= CTX_YELLOW or pct >= CTX_PCT_YELLOW:
        color = YELLOW
    else:
        color = GREEN
    return f"{color}{text}{RESET}"


def segment_rate_limits(data):
    limits = data.get("rate_limits") or {}
    parts = []
    # The 7d reset can be days away, so its time includes the weekday.
    for label, key, time_format in (("5h", "five_hour", "%H:%M"), ("7d", "seven_day", "%a %H:%M")):
        limit = limits.get(key) or {}
        pct = limit.get("used_percentage")
        if pct is None:
            continue
        text = f"{label} {pct:.0f}%"
        resets_at = limit.get("resets_at")
        if resets_at is not None:
            text += f" ↺ {time.strftime(time_format, time.localtime(resets_at))}"
        color = threshold_color(pct, RL_YELLOW, RL_RED)
        parts.append(f"{color}{text}{RESET}" if color else text)
    return f" {GRAY}·{RESET} ".join(parts)


def segment_lines(data):
    cost = data.get("cost") or {}
    added = cost.get("total_lines_added") or 0
    removed = cost.get("total_lines_removed") or 0
    if not (added or removed):
        return None
    return f"+{added} −{removed}"


SEGMENTS = (segment_dir, segment_model, segment_context, segment_rate_limits, segment_lines)


def safe(fn, data):
    try:
        return fn(data)
    except Exception:
        return None


def main():
    data = {}
    try:
        data = json.load(sys.stdin)
        segments = (safe(fn, data) for fn in SEGMENTS)
        print(SEP.join(filter(None, segments)) or "Claude Code")
    except Exception:
        print(safe(segment_model, data) or "Claude Code")


if __name__ == "__main__":
    main()
