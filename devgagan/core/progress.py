"""Zero-dependency progress formatting and smooth speed tracking."""
import math
import time


def humanbytes(size):
    if not size or size <= 0:
        return "0 B"
    value = float(size)
    power = 1024.0
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    index = 0
    while value >= power and index < len(units) - 1:
        value /= power
        index += 1
    if index == 0:
        return f"{int(value)} B"
    return f"{value:.2f} {units[index]}"


def format_duration(seconds):
    if seconds is None or seconds < 0 or not math.isfinite(seconds):
        return "--"
    total = int(round(seconds))
    if total <= 0:
        return "0s"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts[:3])


def build_bar(percentage, width=10):
    clamped = max(0.0, min(100.0, float(percentage)))
    filled = int(round((clamped / 100.0) * width))
    filled = max(0, min(width, filled))
    return "▰" * filled + "▱" * (width - filled)


class ProgressTracker:
    """Rate-limits Telegram progress edits with EMA-smoothed speed and ETA."""

    def __init__(self, interval=3.0, alpha=0.35, max_entries=512):
        self.interval = float(interval)
        self.alpha = float(alpha)
        self.max_entries = int(max_entries)
        self._state = {}

    def _entry(self, key):
        entry = self._state.get(key)
        if entry is None:
            if len(self._state) >= self.max_entries:
                oldest = min(self._state, key=lambda k: self._state[k]["seen"])
                self._state.pop(oldest, None)
            entry = {"last_edit": 0.0, "last_time": 0.0, "last_bytes": 0,
                     "speed": 0.0, "backoff_until": 0.0, "seen": 0.0}
            self._state[key] = entry
        return entry

    def should_update(self, key, current, total, now=None):
        now = time.time() if now is None else now
        entry = self._entry(key)
        entry["seen"] = now
        if total and current >= total:
            return True
        if now < entry["backoff_until"]:
            return False
        return (now - entry["last_edit"]) >= self.interval

    def record_backoff(self, key, seconds, now=None):
        now = time.time() if now is None else now
        entry = self._entry(key)
        entry["backoff_until"] = now + max(1.0, float(seconds))
        entry["seen"] = now

    def clear(self, key):
        self._state.pop(key, None)

    def update_speed(self, key, current, start_time, now=None):
        now = time.time() if now is None else now
        entry = self._entry(key)
        entry["seen"] = now
        elapsed = max(0.001, now - start_time)
        instant = 0.0
        if entry["last_time"] > 0 and now > entry["last_time"] and current >= entry["last_bytes"]:
            instant = (current - entry["last_bytes"]) / (now - entry["last_time"])
        else:
            instant = current / elapsed if current > 0 else 0.0
        if entry["speed"] <= 0:
            entry["speed"] = instant
        elif instant > 0:
            entry["speed"] = self.alpha * instant + (1.0 - self.alpha) * entry["speed"]
        entry["last_time"] = now
        entry["last_bytes"] = current
        entry["last_edit"] = now
        return entry["speed"], elapsed

    def render(self, title, current, total, start_time, key=None, now=None):
        now = time.time() if now is None else now
        elapsed = max(0.001, now - start_time)
        if key is not None:
            speed, elapsed = self.update_speed(key, current, start_time, now=now)
        else:
            speed = (current / elapsed) if current > 0 else 0.0
        if total and total > 0:
            pct = max(0.0, min(100.0, (current * 100.0) / total))
            bar = build_bar(pct)
            remaining = max(0.0, total - current)
            eta = format_duration(remaining / speed) if speed > 0 and remaining > 0 else ("0s" if remaining <= 0 else "--")
            size_line = f"{humanbytes(current)} / {humanbytes(total)}"
        else:
            pct = 0.0
            bar = build_bar(0.0)
            eta = "--"
            size_line = humanbytes(current)
        if total and current >= total and key is not None:
            self.clear(key)
        return (
            f"{title}\n"
            f"`{bar}` **{pct:.1f}%**\n"
            f"• **Done:** `{size_line}`\n"
            f"• **Speed:** `{humanbytes(speed)}/s`\n"
            f"• **ETA:** `{eta}`  •  **Elapsed:** `{format_duration(elapsed)}`"
        )


tracker = ProgressTracker(interval=3.0)
