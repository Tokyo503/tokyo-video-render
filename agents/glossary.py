# -*- coding: utf-8 -*-
"""Round 62 #1: how names from the shows and games are spelled on this channel (config/glossary.json).

On 2026-10-15 a viewer asked for V9Cwu6_mPIE to be corrected: its voice-over and karaoke said «الغير فايف» (Gear 5 is
«الجير فايف»). The writer and the narrator now get the list in their prompt (guide()), and the approver fixes any wrong
spelling still in a script before it can be approved (fix(), the voice-over goes back to the narrator), so a misspelled
name never reaches a render. Stdlib only; an unreadable file = an empty list (nothing changes).
"""
import json, os

_G = []


def pairs():
    """[(wrong, right)], longest wrong first so a longer phrase wins over a part of it."""
    if not _G:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "glossary.json"),
                      encoding="utf-8") as fh:
                d = json.load(fh).get("wrong_to_right") or {}
            _G.append(sorted(((str(k).strip(), str(v).strip()) for k, v in d.items() if str(k).strip() and str(v).strip()),
                             key=lambda p: -len(p[0])))
        except Exception:  # noqa: BLE001 - no glossary = no change
            _G.append([])
    return _G[0]


def guide():
    """The line the writer and narrator prompts get ('' when the list is empty)."""
    p = pairs()
    if not p:
        return ""
    return ("\n\nإملاء الأسماء في القناة (التزم فيه حرفياً بالكتابة وبالنطق): "
            + "، ".join("اكتب «%s» مو «%s»" % (right, wrong) for wrong, right in p) + ".")


def hits(text):
    """The wrong spellings found in text. Pure."""
    t = text or ""
    return [w for w, _r in pairs() if w in t]


def fix(text):
    """text with every wrong spelling replaced. Pure."""
    t = text or ""
    for w, r in pairs():
        t = t.replace(w, r)
    return t
