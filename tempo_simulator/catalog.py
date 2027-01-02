"""Reproducible, synthetic city families. Rates are scenario inputs, not Lyon measurements."""

FAMILIES = {
    "isolated": ("Carrefour isolé", {}, 850),
    "crossing": ("Passage piéton", {"max_lanes": 1}, 720),
    "corridor": ("Corridor", {"intersections": 5}, 1200),
    "grid": ("Grille", {"cols": 3, "rows": 3}, 1600),
    "irregular": ("Rues irrégulières", {"cols": 4, "rows": 3}, 1550),
    "downtown": (
        "Centre-ville",
        {"cols": 4, "rows": 3, "one_way_ratio": 0.45, "max_lanes": 1},
        1150,
    ),
    "river": ("Rivière et pont", {"cols": 4, "rows": 3}, 1450),
    "radial": ("Réseau radial", {"arms": 5, "rings": 2}, 1200),
    "boulevard": ("Boulevard", {"intersections": 6, "max_lanes": 3}, 2450),
    "bypass": ("Périphérique", {"interchanges": 3, "max_lanes": 3}, 5800),
    "roundabout": ("Giratoire à feux", {"intersections": 5, "max_lanes": 1}, 980),
    "residential": ("Résidentiel", {"intersections": 10, "max_lanes": 1}, 720),
    "mixed": ("Quartier mixte", {"intersections": 10, "turning_lanes": True}, 1550),
}

# vehicle multiplier, walk demand/h, temporal profile
LEVELS = {
    "night": (0.12, 45, "steady"),
    "regular": (1.0, 360, "steady"),
    "shops": (0.65, 1350, "steady"),
    "industry": (1.25, 85, "peak"),
    "rush": (1.4, 950, "peak"),
    "school": (0.8, 180, "steady"),
    "saturation": (None, 360, "steady"),
}


def scenario(kind, level, seed=431):
    _, opts, base = FAMILIES[kind]
    city = {
        "seed": seed,
        "topology": kind,
        "pedestrian_crossings": True,
        "main_roads": 1,
        "min_road_length": 100,
        "max_road_length": 180,
        **opts,
    }
    if kind == "radial":
        city.update(min_road_length=60, max_road_length=200)
    if kind == "roundabout":
        city.update(min_road_length=50, max_road_length=72)
    if kind == "bypass":
        city.update(min_road_length=180, max_road_length=250)
    mult, peds, profile = LEVELS[level]
    traffic = {
        "seed": seed + 10000,
        "duration_s": 300,
        "pedestrians_per_hour": peds,
        "profile": profile,
    }
    if mult is None:
        traffic["load"] = 1.2
    else:
        traffic["vehicles_per_hour"] = round(base * mult)
    if kind == "bypass":
        traffic.update(
            axis_share=0.60,
            flows=[
                {
                    "origin": 6,
                    "destination": 2,
                    "share": 0.12,
                    "start_s": 90,
                    "end_s": 210,
                },
                {
                    "origin": 7,
                    "destination": 3,
                    "share": 0.08,
                    "start_s": 90,
                    "end_s": 210,
                },
            ],
        )
    if kind == "boulevard":
        traffic["axis_share"] = 0.55
    if kind == "mixed":
        traffic["axis_share"] = 0.32
    if level == "school":
        target = {
            "radial": "hub",
            "crossing": "walk",
            "roundabout": "r0",
            "bypass": "n1",
            "mixed": "h1",
            "residential": "h1",
            "boulevard": "b2",
        }.get(kind, "n0x0")
        traffic["pedestrian_bursts"] = [
            {"junction": target, "start_s": 100, "end_s": 200, "per_hour": 1550}
        ]
    return {"city": city, "traffic": traffic}
