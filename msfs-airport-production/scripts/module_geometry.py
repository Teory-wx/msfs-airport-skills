"""Metric source meshes, with no Blender or SDK dependency.

mast(18, 6) and bay(6.0, 3.6, 4) return (parts, anchors).
Choose lod=0 (detail), 1 (intermediate) or 2 (silhouette), one mesh set at a time.
Each part is (name, material_role, xyz_vertices, faces) with zero-based indices.
Coordinates are right-handed, +Z up, front towards -Y. Each pane is one optical
surface. Give it a two-sided material if the interior must also be visible.
Dimensions below are illustrative modelling limits, not airfield specifications.
"""
from math import cos, isfinite, radians, sin, tan, tau


def _check(value, low, high, label, integer=False):
    if (type(value) not in ((int,) if integer else (float, int)) or
            not low <= value <= high or not isfinite(value)):
        raise ValueError(f"{label} must be {'an integer ' if integer else ''}in [{low}, {high}]")


class _Part:
    """Collect same-material solids in a single part while keeping their own edges."""

    def __init__(self, parts, name, role):
        self.v, self.f = [], []
        parts.append((name, role, self.v, self.f))

    def loft(self, rings):
        # Equal-length CCW rings, facing the positive sweep direction.
        start, n = len(self.v), len(rings[0])
        for ring in rings:
            self.v.extend(ring)
        end = start + (len(rings) - 1) * n
        for off in range(start, end, n):
            for i in range(n):
                j = (i + 1) % n
                self.f.append((off + i, off + j, off + n + j, off + n + i))
        for off, reverse in ((start, True), (end, False)):
            if n == 4:
                cap = tuple(range(off, off + n))
                self.f.append(cap[::-1] if reverse else cap)
            else:
                center = len(self.v)
                self.v.append(tuple(sum(p[k] for p in self.v[off:off+n]) / n for k in range(3)))
                for i in range(n):
                    face = (center, off + i, off + (i + 1) % n)
                    self.f.append(face[::-1] if reverse else face)

    def box(self, x0, x1, y0, y1, z0, z1):
        self.loft([[(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)] for z in (z0, z1)])

    def plate(self, x0, x1, seat, front, z0, z1, extension=()):
        # The perimeter lip seats on the other part. Recess the unseen centre
        # so the two closed solids do not share overlapping, coplanar faces.
        step = .001 if front > seat else -.001
        rings = []
        for y, a, b, low, high in ((seat+step, x0+.002, x1-.002, z0+.002, z1-.002),
                                  (seat, x0, x1, z0, z1), (front, x0, x1, z0, z1), *extension):
            ring = [(a, y, low), (b, y, low), (b, y, high), (a, y, high)]
            rings.append(ring[::-1] if step > 0 else ring)
        self.loft(rings)

    def ribbed(self, rings, ribs, back=False):
        """Loft a rectangular casing with integral fins or mounting arms.

        Divide corresponding edges of every ring into the same number of
        panels. Each end panel sweeps directly into its rib, without buried
        caps, intersecting boxes or T-junctions. Order ribs from left to right.
        """
        n = len(ribs)

        def push(points):
            i = len(self.v)
            self.v.extend(points)
            return list(range(i, len(self.v)))

        def bridge(a, b):
            for j in range(len(a)):
                self.f.append((a[j-1], a[j], b[j], b[j-1]))

        # Place panel boundaries between adjacent ribs, including uneven banks.
        host = rings[0 if back else -1]
        xs = [sum(p[0] for p in rib[0])/4 for rib in ribs]
        cuts = [0.] + [((x+y)/2-host[0][0])/(host[1][0]-host[0][0])
                       for x, y in zip(xs, xs[1:])] + [1.]

        def edge(a, b):
            return [tuple(x+(y-x)*t for x, y in zip(a, b)) for t in cuts]

        sections = [push(edge(a, b) + edge(d, c)[::-1]) for a, b, c, d in rings]
        for one, two in zip(sections, sections[1:]):
            bridge(one, two)
        for side, section in enumerate((sections[0], sections[-1])):
            for i, rib in enumerate(ribs):
                ring = [section[i], section[i+1], section[-i-2], section[-i-1]]
                if side == 0:
                    ring.reverse()
                if back == (side == 0):
                    for points in rib:
                        other = push(points[::-1] if back else points)
                        bridge(ring, other)
                        ring = other
                self.f.append(tuple(ring))

    def round(self, x, y, profile, sides=12):
        circle = [(cos(tau*i/sides), sin(tau*i/sides)) for i in range(sides)]
        self.loft([[(x + u*r, y + v*r, z) for u, v in circle] for z, r in profile])


def _mast_detail(parts, pole, h, r, plate, radius):
    """Detailed collar, bolts, inspection hatch and handle, seen at close range."""
    pole.round(0., 0., [(.207, plate-.008), (.205, plate), (.246, plate), (.255, plate-.01),
                          (.255, r+.035), (.289, r+.035), (.332, r),
                          (h-.22, .074), (h-.20, .054), (h-.20, .013),
                          (h-.035, .013), (h, .004)], 16)
    bolts = _Part(parts, "AnchorBolts", "dark")
    for i in range(8):
        angle = tau * (i + .5) / 8
        bolts.round((r+.078)*cos(angle), (r+.078)*sin(angle),
                    [(.256, .024), (.255, .028), (.263, .028), (.263, .021), (.291, .021),
                     (.295, .017), (.295, .012), (.31, .012)], 6)
    # The bent hatch follows the two rear facets. Its centre line rests
    # on the tapered shaft and the side flanges clear it even on short masts.
    hatch = _Part(parts, "ServiceHatch", "dark")
    rear = radius(.94)+.020
    offset = .9*tan(tau/32)*min(.057, radius(1.26)*sin(tau/16))
    hatch.loft([[(-.057, radius(z)-offset, z), (0., radius(z), z),
                 (.057, radius(z)-offset, z), (.057, rear, z), (-.057, rear, z)]
                for z in (.62, 1.26)])
    pole.plate(-.04, .04, rear, rear+.008, .649, 1.231)
    hatch.plate(.007, .026, rear+.008, rear+.020, .912, .977)


def mast(height_m, heads, *, lod=0):
    """Floodlight mast. Height 5–80 m including finial, 1–16 heads.

    Base is at ground level. The front of each lamp is tilted down.
    lamp_axis and lamp_target describe the central aiming line. The numbered
    origin/target pairs are for actual lamp placement. No light is baked in.
    """
    _check(height_m, 5, 80, "height_m")
    _check(heads, 1, 16, "heads", True)
    _check(lod, 0, 2, "lod", True)
    h = float(height_m)
    parts, anchors = [], {"base": (0., 0., 0.), "tip": (0., 0., h)}
    # Perimeter-seated base plate, tapered collar, galvanized shaft and finial.
    r = .099 + .0028*h
    plate = r + .128
    foot = plate + .085
    _Part(parts, "Plinth", "concrete").box(-foot, foot, -foot, foot, 0., .205)
    pole = _Part(parts, "Flange_Shaft_Finial", "metal")

    def radius(z):
        return r - (r-.074)*(z-.332)/(h-.552)

    # Preserve the shaft profile where the crossarms seat and the finial height.
    if lod == 0:
        _mast_detail(parts, pole, h, r, plate, radius)
    elif lod == 1:
        pole.round(0., 0., [(.207, plate-.008), (.205, plate), (.255, plate), (.255, r+.035),
                            (.332, r), (h-.22, .074), (h-.20, .013), (h, .004)], 12)
    else:
        pole.round(0., 0., [(.207, r-.008), (.205, r), (.332, r), (h-.22, .074), (h, .004)], 8)

    rows = 1 if heads <= 6 else 2
    beam = _Part(parts, "Crossarms", "metal")
    theta = radians(25)
    c, s = cos(theta), sin(theta)
    origins = []
    for row in range(rows):
        n = heads if rows == 1 else ((heads+1)//2 if row == 0 else heads//2)
        z = h - .53 - .61*row
        span = .545*(n-1)/2 + .159
        # Beam rear is tangent to the shaft. Sweep its forward face
        # directly into the inclined supports, clear of the cooling fins.
        lo, hi = z+.098-.055, z+.098+.055
        base = [[(-span, -radius(lo), lo), (span, -radius(lo), lo),
                 (span, -radius(hi), hi), (-span, -radius(hi), hi)],
                [(-span, -.153, lo), (span, -.153, lo), (span, -.153, hi), (-span, -.153, hi)]]
        supports = []
        for k in range(n):
            x = .545 * (k - (n-1)/2)
            key = f"Lamp_{len(origins)+1:02d}"

            def local(u, v, w):
                return (x + u, -.36 + v*c - w*s, z + v*s + w*c)

            def shell(sections, offset=0.):
                # Sweep from rear to front. X cross local Z is local -Y.
                return [[local(offset + a*half_w, depth, b*half_h)
                         for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                        for depth, half_w, half_h in sections]

            neck = [(x+u, -.153, z+.098+w) for u, w in
                    ((-.032, -.031), (.032, -.031), (.032, .031), (-.032, .031))]
            supports.append([neck] + shell([(.132, .032, .031), (.133, .029, .028)]))
            case = _Part(parts, key + "_Housing", "dark")
            casing = [(.132, .149, .088), (.032, .227, .149),
                      (-.019, .227, .149), (-.032, .214, .136)]
            if lod == 0:
                fins = [shell([(.132, .005, .074), (.163, .005, .074)], offset)
                        for offset in (-.136, -.099, -.062, .062, .099, .136)]
                case.ribbed(shell(casing), fins, back=True)
            elif lod == 1:
                case.loft(shell(casing))
            else:
                # Carry the housing to the original lens seat when omitting the bezel.
                case.loft(shell([(.132, .227, .149), (-.041, .227, .149)]))
            # Recess the hidden face of each component, leaving a continuous
            # seating rim on the preceding face. The lens aiming point stays put.
            if lod < 2:
                _Part(parts, key + "_Bezel", "metal").loft(shell(
                    [(-.033, .199, .121), (-.032, .203, .125), (-.041, .197, .119)]))
            _Part(parts, key + "_Lens", "light").loft(shell(
                [(-.042, .181, .103), (-.041, .184, .106), (-.046, .184, .106)]))
            origins.append(local(0., -.046, 0.))
            anchors[key + "_origin"] = origins[-1]
            anchors[key + "_target"] = local(0., -1.046, 0.)
        beam.ribbed(base, supports)
    axis = tuple(sum(p[i] for p in origins) / heads for i in range(3))
    anchors["lamp_axis"] = axis
    anchors["lamp_target"] = (axis[0], axis[1]-c, axis[2]-s)
    return parts, anchors


def bay(width_m, height_m, panes, *, lod=0):
    """Repeatable curtain wall. Width 0.6–24 m, height 0.6–15 m.

    Use 1–24 vertical lights, centre pitch at least 0.42 m. Place the next bay
    with its sill_left on sill_right. Each jamb ends 3 mm inside the datum.
    The outside point gives the front direction relative to the wall centre.
    """
    _check(width_m, .6, 24, "width_m")
    _check(height_m, .6, 15, "height_m")
    _check(panes, 1, 24, "panes", True)
    _check(lod, 0, 2, "lod", True)
    width, h = float(width_m), float(height_m)
    pitch = width / panes
    if pitch < .42:
        raise ValueError("width_m / panes must be at least 0.42 m")
    parts = []
    anchors = {"sill_left": (0., 0., 0.), "sill_right": (width, 0., 0.),
               "head_left": (0., 0., h), "head_right": (width, 0., h),
               "center": (width/2, 0., h/2), "outside": (width/2, -1., h/2)}
    structure = _Part(parts, "Mullions_Transoms", "metal")
    if lod == 0:
        gaskets = _Part(parts, "GlazingSeals", "rubber")
    if lod < 2:
        caps = _Part(parts, "PressureCaps", "dark")
    if lod == 0:
        fixings = _Part(parts, "FixingCleats", "metal")
        fasteners = _Part(parts, "CleatBolts", "dark")
    for i in range(panes + 1):
        x = i*pitch

        def edges(half, reveal=.003):
            return max(reveal, x-half), min(width-reveal, x+half)

        # Keep each glass opening. The intermediate profile folds the gasket
        # into the cap. The silhouette profile uses one section per member.
        if lod == 2:
            structure.box(*edges(.041), -.039, .126, 0., h)
            continue
        left, right = edges(.032)
        structure.box(left, right, .006, .126, 0., h)
        if lod == 1:
            caps.plate(*edges(.031, .0038), .006, .004, .001, h-.001,
                       [(.002, *edges(.041, .0034), .001, h-.001),
                        (-.039, *edges(.041, .0034), .001, h-.001)])
            continue
        gaskets.plate(*edges(.031, .0038), .006, .004, .002, h-.002,
                      [(.002, *edges(.041, .0038), .002, h-.002),
                       (-.014, *edges(.041, .0038), .002, h-.002)])
        caps.plate(*edges(.033, .0034), -.014, -.039, .001, h-.001)
        mid = (left + right)/2
        for z in (.099, h-.099):
            # Form the projecting shelf and its backplate as one closed T.
            fixings.plate(left+.002, right-.002, .126, .142, z-.062, z+.062,
                          [(y, left+.004, right-.004, z-.008, z+.008) for y in (.142, .204)])
            fasteners.round(mid, .174, [(z+.009, .007), (z+.008, .009), (z+.017, .009)], 6)
    for i in range(panes):
        x0, x1 = i*pitch, (i+1)*pitch
        for lo, hi in ((.004, .065), (h-.065, h-.004)):
            low, high = max(.003, lo-.009), min(h-.003, hi+.009)
            if lod == 2:
                structure.box(x0+.0415, x1-.0415, -.037, .106, low, high)
                continue
            structure.box(x0+.0325, x1-.0325, .01, .106, lo, hi)
            if lod == 1:
                caps.plate(x0+.0415, x1-.0415, .01, .008, lo, hi,
                           [(.006, x0+.0415, x1-.0415, low, high),
                            (-.037, x0+.0415, x1-.0415, low, high)])
                continue
            gaskets.plate(x0+.0415, x1-.0415, .01, .008, lo, hi,
                          [(y, x0+.0415, x1-.0415, low, high) for y in (.006, -.015)])
            caps.plate(x0+.034, x1-.034, -.015, -.037, lo+.002, hi-.002)
        pane = _Part(parts, f"Glass_{i+1:02d}", "glass")
        # Trim the optical sheet to the seal opening. The outside covers
        # overlap the end joints in projection, not through the rubber.
        pane.v.extend([(x0+.041, 0., .074), (x1-.041, 0., .074),
                       (x1-.041, 0., h-.074), (x0+.041, 0., h-.074)])
        pane.f.append((0, 1, 2, 3))
    return parts, anchors
