"""The timeline (design §8.5): game days on the play clock, world events, and when each agent writes."""

import random

import numpy as np


def resolve_events(events: list[dict], rng: random.Random) -> list[dict]:
    """Pick a day for each event (a random one within its window), in day order."""
    out = []
    for e in events:
        first, last = e.get("days", [e.get("day")] * 2)
        out.append({"day": round(rng.uniform(first, last), 2), "title": e["title"], "text": e["text"],
                    "spikes": list(e.get("spikes", [])), "evidence": dict(e.get("evidence", {}))})
    return sorted(out, key=lambda e: e["day"])


def day_at(t: float, play_start: float, play_end: float, days: float) -> float:
    """The game day at real time t: day 0 when play starts, `days` when it ends."""
    return max(0.0, min(days, (t - play_start) / (play_end - play_start) * days))


def time_of_day(day: float, play_start: float, play_end: float, days: float) -> float:
    return play_start + day / days * (play_end - play_start)


def write_times(n: int, start: float, end: float, play_start: float, play_end: float, pace: dict,
                event_spikes: list[float], rate: float, rng: random.Random) -> list[float]:
    """n writing times between start and end, following the pace curve: a density rising from pace.start to pace.end
    across play, with pace.spikes_per_group random spikes and a spike at each of event_spikes. At most `rate` a
    second. A late start squeezes everyone into the time left."""
    gap = 1 / rate if rate > 0 else 0
    if n <= 0:
        return []
    if end - start < n * gap + 1:  # no room for a curve: as fast as allowed from the start
        return [start + i * gap for i in range(n)]

    t = np.arange(start, end, 1.0)
    p = (t - play_start) / max(play_end - play_start, 1)
    density = pace["start"] + (pace["end"] - pace["start"]) * np.clip(p, 0, 1)
    width = pace["spike_minutes"] * 60
    spikes = [(rng.uniform(play_start, play_end), pace["spike_height"]) for _ in range(pace["spikes_per_group"])]
    spikes += [(c, pace["event_spike_height"]) for c in event_spikes]
    for centre, height in spikes:
        density = density + height * np.exp(-0.5 * ((t - centre) / width) ** 2)

    cdf = np.cumsum(density)
    cdf /= cdf[-1]
    # Stratified: one time per equal slice of the curve, at a random point in it
    times = [float(t[min(np.searchsorted(cdf, (i + rng.random()) / n), len(t) - 1)]) + rng.random() for i in range(n)]
    times.sort()
    for i in range(1, n):  # keep within the rate limit
        times[i] = max(times[i], times[i - 1] + gap)
    overflow = times[-1] - end
    if overflow > 0:  # pushed past the end: pack the tail back
        times[-1] = end
        for i in range(n - 2, -1, -1):
            times[i] = min(times[i], times[i + 1] - gap)
    return [max(start, x) for x in times]
