# -*- coding: utf-8 -*-
"""Tokyo 503 - the channel's pillar split, in ONE place (round 31 #3).

The split lives in config/pillars.json and every agent reads it from here. Before this the numbers were copied into
the writer, the dispatcher, the seed converter and the guards; on 2026-10-03 one copy was missed and the writer kept
steering by 50/30/20 for a night (4 Anime, 0 Gardening). test_agent_rules.SinglePillarSplit fails if any agent file
holds its own pillar numbers again. No other imports, so the tests can load it as it is.
"""
import json
import math
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "pillars.json")
PILLARS = ("Gaming", "Anime", "Gardening")


def _load():
    with open(PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    split = dict((p, float(data["split"][p])) for p in PILLARS)
    if abs(sum(split.values()) - 1) > 0.001 or min(split.values()) <= 0:
        raise ValueError("config/pillars.json: the split must be positive and add up to 1, got %s" % split)
    return split


SPLIT = _load()
LABEL = "/".join("%d" % round(SPLIT[p] * 100) for p in PILLARS)            # "40/30/30"
PCT = "، ".join("%s %d%%" % (p, round(SPLIT[p] * 100)) for p in PILLARS)   # "Gaming 40%، Anime 30%، Gardening 30%"


def caps(stock=30, spare=2):
    """The writer's stock cap per pillar (round 26 #5): ceil(stock x share) + spare. Round 84 #1: config/pillars.json
    "writer_caps" overrides a pillar (Gaming 4 - its release news ages while one Gaming render a day takes it out)."""
    out = dict((p, int(math.ceil(round(stock * SPLIT[p], 6))) + spare) for p in PILLARS)
    try:
        with open(PATH, encoding="utf-8") as fh:
            over = json.load(fh).get("writer_caps") or {}
        for p, v in over.items():
            if p in out:
                out[p] = int(v)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return out
