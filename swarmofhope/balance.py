"""How much work each device should take, from its battery, charger, CPU load and heat.

A desktop on mains power gives its full share. A phone or laptop on battery gives less as
the battery runs down, and a device that is hot or busy with other work gives less too.
The coordinator splits the layers in proportion to memory x factor, and moves layers
while the model talks when the factors change enough (see Coordinator.rebalance_now).
"""
from __future__ import annotations

MIN_FACTOR = 0.1  # below this, a device leaves the chain if the others can hold its layers
MOVE_LAYER_SHARE = 1 / 12  # move layers only when at least this share of them (and 1 or more) change device
MOVE_COOLDOWN_S = 20.0  # and not more often than this


def power_factor(power: dict | None) -> float:
    """1.0 = full share. Smaller numbers give the device fewer layers."""
    if not power:
        return 1.0
    f = 1.0
    battery, charging = power.get("battery"), power.get("charging")
    if battery is not None and not charging:
        b = max(0, min(100, int(battery)))
        if b < 10:
            f = 0.05
        elif b < 20:
            f = 0.2
        elif b < 40:
            f = 0.45
        elif b < 70:
            f = 0.75
        else:
            f = 0.9
    load = power.get("load")
    if load is not None:
        f *= max(0.3, 1.0 - 0.7 * min(max(float(load), 0.0), 1.0))
    if power.get("hot"):
        f *= 0.5
    return round(f, 2)


def why(power: dict | None) -> str:
    """A short reason, in plain words, for a factor under 1 (empty when the factor is 1)."""
    if not power:
        return ""
    parts = []
    if power.get("battery") is not None and not power.get("charging"):
        parts.append(f"battery {power['battery']}%")
    if (power.get("load") or 0) >= 0.3:
        parts.append(f"CPU {round(power['load'] * 100)}% busy with other work")
    if power.get("hot"):
        parts.append("hot")
    return ", ".join(parts)


def min_move(num_layers: int) -> int:
    """The fewest layers worth a move: small changes are not worth the work and would come and go."""
    return max(1, int(num_layers * MOVE_LAYER_SHARE))


def layers_moved(old: dict, new: dict) -> int:
    """How many layers change device between two plans ({device id: (start, end)})."""
    owner_old = {i: dev for dev, (s, e) in old.items() for i in range(s, e)}
    owner_new = {i: dev for dev, (s, e) in new.items() for i in range(s, e)}
    return sum(1 for i, dev in owner_new.items() if owner_old.get(i) != dev)
