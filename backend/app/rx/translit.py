"""Rough Latin spelling of Indian scripts, only to compare a heard word with a medicine name.

The Indic Unicode blocks share one layout, so a single table by offset covers Devanagari, Bengali,
Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada and Malayalam.
"""
import re
import unicodedata
from difflib import SequenceMatcher

_VOWEL = {5: "a", 6: "a", 7: "i", 8: "i", 9: "u", 10: "u", 11: "ri", 14: "e", 15: "e", 16: "ai", 13: "e",
          17: "o", 18: "o", 19: "o", 20: "au"}
_SIGN = {0x3E: "a", 0x3F: "i", 0x40: "i", 0x41: "u", 0x42: "u", 0x43: "ri", 0x45: "e", 0x46: "e", 0x47: "e",
         0x48: "ai", 0x49: "o", 0x4A: "o", 0x4B: "o", 0x4C: "au"}
_CONS = dict(zip(range(0x15, 0x3A), [
    "k", "kh", "g", "gh", "n", "ch", "ch", "j", "jh", "n", "t", "th", "d", "dh", "n", "t", "th", "d", "dh", "n",
    "n", "p", "f", "b", "bh", "m", "y", "r", "r", "l", "l", "l", "v", "sh", "sh", "s", "h"], strict=True))
_NUKTA = {0x58: "k", 0x59: "kh", 0x5A: "g", 0x5B: "z", 0x5C: "d", 0x5D: "dh", 0x5E: "f", 0x5F: "y"}


def latin(text: str) -> str:
    out: list[str] = []
    for ch in unicodedata.normalize("NFC", text):
        cp = ord(ch)
        if not 0x0900 <= cp <= 0x0D7F:
            out.append(ch)
            continue
        off = cp & 0x7F
        if off in _CONS or off in _NUKTA:
            out.append((_CONS.get(off) or _NUKTA[off]) + "a")
        elif off in _SIGN or off == 0x4D:
            if out and out[-1].endswith("a") and len(out[-1]) > 1:
                out[-1] = out[-1][:-1]
            out.append(_SIGN.get(off, ""))
        elif off in _VOWEL:
            out.append(_VOWEL[off])
        elif off in (1, 2):
            out.append("n")
        elif 0x66 <= off <= 0x6F:
            out.append(str(off - 0x66))
    return "".join(out)


def skeleton(word: str) -> str:
    """Consonant outline: spelling and vowel differences between scripts mostly disappear."""
    w = latin(word).lower()
    for a, b in (("ph", "f"), ("ck", "k"), ("x", "ks"), ("q", "k"), ("z", "j"), ("w", "v"), ("ce", "se"), ("ci", "si"),
                 ("cy", "si"), ("ch", "c"), ("sh", "s"), ("th", "t"), ("dh", "d"), ("kh", "k"), ("bh", "b"), ("gh", "g")):
        w = w.replace(a, b)
    w = w.replace("c", "k").replace("j", "s").replace("y", "i")
    w = re.sub(r"[^a-z]", "", w)
    return re.sub(r"(.)\1+", r"\1", w[:1] + re.sub(r"[aeiou]", "", w[1:]))


def sounds_in(name: str, said: str) -> float:
    """How well `name` can be heard anywhere in `said` (0 to 1)."""
    words = re.findall(r"[^\W_]+(?:[\u0900-\u0D7F]+)*", said) or said.split()
    words = [w for w in said.replace("-", " ").split() if w] or words
    best = 0.0
    soft = re.sub(r"(?i)g(?=[eiy])", "j", name)  # Gelusil is said with a J
    if soft != name:
        best = sounds_in(soft, said)
    for part in [p for p in re.split(r"[^A-Za-z]+", name) if len(p) >= 3] or [name]:
        target = skeleton(part)
        if not target:
            continue
        for i in range(len(words)):
            for n in (1, 2, 3):
                heard = skeleton("".join(words[i : i + n]))
                if heard:
                    best = max(best, SequenceMatcher(None, target, heard).ratio())
    return best
