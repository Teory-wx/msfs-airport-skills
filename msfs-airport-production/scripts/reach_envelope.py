"""Check radial, telescopic boarding bridges against a local door-target grid.
Units are metres/degrees, XY plan, +Z up, positive yaw counter-clockwise from +X.
Use references/reach-example.json for the exact input format.
"""
import argparse
import itertools
import math
import sys
from audit_common import Report, number, load_json, run

AXES = ("length_m", "tilt_deg", "swivel_deg", "cab_deg")


def angle(deg):
    return (deg + 180.0) % 360.0 - 180.0


def vector(values, length=None):
    if not isinstance(values, list) or not values or (length and len(values) != length):
        raise ValueError(f"Bad vector {values!r}, expected {length or 'one or more'} numbers")
    return tuple(map(number, values))


def solve(hub, rest, hinge, lip, door, normal):
    # The contact lip at the bottom of the door and the cabin pivot are level.
    # Deduct the lip along the aircraft normal, not along the bridge.
    a = math.radians(normal)
    x = door[0] - lip * math.cos(a) - hub[0]
    y = door[1] - lip * math.sin(a) - hub[1]
    h = door[2] - hub[2]
    plan = math.hypot(x, y) - hinge
    if plan <= 0:
        raise ValueError("Head pivot is inside or coincident with the hinge radius")
    az = math.degrees(math.atan2(y, x))
    return dict(length_m=math.hypot(plan, h), tilt_deg=math.degrees(math.atan2(h, plan)),
                swivel_deg=angle(az - rest), cab_deg=angle(normal - az))


def limits_of(spec):
    if set(spec) - set(AXES) or not {"length_m", "tilt_deg"} <= set(spec):
        raise ValueError("Supply length_m and tilt_deg. Optional swivel_deg and cab_deg.")
    result = {}
    for k, v in spec.items():
        lo, hi = vector(v, 2)
        if lo > hi or (k == "length_m" and lo < 0):
            raise ValueError(f"Invalid range {k}={v}")
        result[k] = lo, hi
    return result


def evaluate(data, rep):
    grid = data.get("offsets", {})
    names = ("x_m", "y_m", "yaw_deg")
    if set(grid) - set(names):
        raise ValueError(f"Unknown offset keys {set(grid) - set(names)}")
    deltas = [vector(grid.get(name, [0])) for name in names]
    rows, total, failed = [], 0, 0
    labels = set()
    for s in data["stands"]:
        site = str(s["id"])
        if site in labels:
            raise ValueError(f"Repeated stand {site}")
        labels.add(site)
        hub = vector(s["hub_m"], 3)
        ref = vector(s["aircraft_ref_m"], 2)
        rest = number(s["rest_deg"])
        rig = s.get("rig", data.get("rig"))
        if not rig:
            raise ValueError(f"No rig for {site}")
        hinge, lip = number(rig["hinge_m"]), number(rig["lip_m"])
        if min(hinge, lip) < 0:
            raise ValueError("Negative offsets are unsupported in this radial rig")
        limits = limits_of(rig["limits"])
        if len(limits) < len(AXES):
            rep.add("unbounded_axes", f"{site} {sorted(set(AXES)-set(limits))}", review=True)
        targets = s.get("targets", data.get("targets"))
        if not targets:
            raise ValueError(f"No test targets for stand {site}")
        ids = set()
        for target in targets:
            label = str(target["name"])
            if label in ids:
                raise ValueError(f"Duplicate target name {label} at {site}")
            ids.add(label)
            x, y = vector(target["door_offset_m"], 2)
            heights = vector(target["sill_z_m"])
            normal = number(target["contact_deg"])
            extrema = {}
            cases = rejected = 0
            for i, j, turn, z in itertools.product(*deltas, heights):
                c, sn = math.cos(math.radians(turn)), math.sin(math.radians(turn))
                door = (ref[0] + i + c*x - sn*y, ref[1] + j + sn*x + c*y, z)
                sample = dict(stand=site, target=label, x_m=i, y_m=j, yaw_deg=turn, z_m=z)
                cases += 1
                try:
                    values = solve(hub, rest, hinge, lip, door, normal + turn)
                except ValueError as exc:
                    rep.add("radial_geometry", f"{sample} {exc}")
                    rejected += 1
                    continue
                errors = []
                for key, value in values.items():
                    if not math.isfinite(value):
                        raise ValueError(f"Overflow at {sample}")
                    low, high = extrema.setdefault(key, [value, value])
                    extrema[key] = [min(low, value), max(high, value)]
                    if key in limits:
                        lo, hi = limits[key]
                        if not lo - 1e-8 <= value <= hi + 1e-8:
                            errors.append(f"{key}={value:.6f} outside [{lo},{hi}]")
                if errors:
                    rejected += 1
                    rep.add("unreachable", f"{sample} {', '.join(errors)}")
            margin = {k: round(min(v[0]-limits[k][0], limits[k][1]-v[1]), 6)
                      for k, v in extrema.items() if k in limits}
            rows.append(dict(stand=site, target=label, cases=cases, outside=rejected,
                             extrema={k: [round(v, 6) for v in pair] for k, pair in extrema.items()},
                             margin_to_nearest_limit=margin))
            total += cases
            failed += rejected
    if not total:
        raise ValueError("No test cases generated")
    rep.data.update(cases=total, outside=failed, stands=len(labels), rows=rows)


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("fixture", help="Local rig / stand / door / offset test matrix (JSON)")
    a.add_argument("--out", help="New JSON report path")
    args = a.parse_args()
    rep = Report("Radial telescoping geometry only. No aircraft mesh, extension order, wheel, seal, terrain, dynamic collision or live simulator verification.")
    evaluate(load_json(args.fixture), rep)
    return rep.finish(args.out)


if __name__ == "__main__":
    sys.exit(run(main))
