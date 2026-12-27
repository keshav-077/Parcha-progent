"""The part of private mode that needs no AI: the trigger word "Hey Scribe", and a few unmistakable phrases.

It can only ever turn listening off. "Scribe" is recognised by its sound, so it works in any script the transcript uses.
"""
import re
import unicodedata

from app.rx.translit import latin, skeleton

# After "Scribe", these mean private at once, even before the sentence ends.
STRONG = {"private", "privacy", "privet", "incognito", "mute", "pause", "personal", "secret", "confidential", "प्राइवेट", "प्रायवेट", "प्राईवेट", "पर्सनल", "पॉज", "ప్రైవేట్", "ప్రైవేటు",
          "ప్రైవసీ", "పర్సనల్", "பிரைவேட்", "ಪ್ರೈವೇಟ್", "പ്രൈവറ്റ്", "প্রাইভেট", "પ્રાઇવેટ", "ਪ੍ਰਾਈਵੇਟ"}
# Of these, the ones that are also ordinary words count only directly after "Hey Scribe" (and "please", "can you"): a patient may have "a personal problem".
LOOSE = {"pause", "personal", "secret", "confidential", "पर्सनल", "पॉज", "పర్సనల్"}
# These need the finished sentence: "Hey Scribe, stop" is a command, "Hey Scribe, stop Telma" is not.
WEAK = {"stop", "off", "band", "bandh", "bund", "ruko", "ruk", "quiet", "aapu", "aapandi", "apandi", "बंद", "रुको", "रुक", "थांब", "थांबव", "ఆపు", "ఆపండి", "ఆపేయ్", "ఆపేయండి", "బంద్",
        "நிறுத்து", "நிறுத்துங்கள்", "ನಿಲ್ಲಿಸು", "ನಿಲ್ಲಿಸಿ", "നിർത്തൂ", "നിർത്തുക", "বন্ধ", "બંધ", "ਬੰਦ"}
FILLER = {"hey", "ok", "okay", "please", "now", "it", "this", "that", "for", "a", "an", "the", "some", "few", "time", "while", "minute", "minutes", "sometime", "doctor", "sir", "madam", "to", "me", "us", "go",
          "turn", "switch", "be", "just", "yourself", "listening", "recording", "record", "mic", "mike", "microphone", "here", "will", "you", "can", "karo", "kar", "do", "dijiye", "kijiye", "karna", "ko", "thoda",
          "thodi", "der", "abhi", "konchem", "sepu", "kasepu", "garu", "करो", "कर", "दो", "दीजिए", "कीजिए", "को", "थोड़ी", "थोड़ा", "देर", "अभी", "रिकॉर्डिंग", "माइक", "सुनना", "కొంచెం", "సేపు", "కాసేపు",
          "గారు", "రికార్డింగ్", "మైక్", "వినడం", "డాక్టర్", "डॉक्टर"}
NOT = {"not", "don't", "dont", "no", "never", "nahi", "nahin", "mat", "नहीं", "मत", "వద్దు", "ledu"}
# Safe anywhere, without the trigger word.
SURE = ["pause recording", "privacy mode", "private mode", "incognito mode", "go incognito", "recording band karo", "recording band kijiye", "recording band kar do", "रिकॉर्डिंग बंद करो", "रिकॉर्डिंग बंद कीजिए",
        "रिकॉर्डिंग बंद कर दो", "रिकॉर्डिंग बंद कर दीजिए", "recording aapandi", "recording aapu", "mic off", "turn off the mic", "switch off the mic", "stop the mic", "mic aapandi", "mic aapu", "mic band karo", "mic band kar do",
        "mic band kar dijiye", "mic band kijiye", "माइक बंद करो", "माइक बंद कर दो", "माइक बंद कर दीजिए", "माइक बंद कीजिए", "మైక్ ఆపండి", "మైక్ ఆపు", "మైక్ ఆఫ్", "రికార్డింగ్ ఆపండి", "రికార్డింగ్ ఆపు"]
# Only as the whole rest of the sentence: "don't record this", not "don't record your sugar after food".
ENDING = ["go private", "stop recording", "stop listening", "off the record", "don't record", "do not record", "dont record", "record mat karo", "record mat kijiye", "रिकॉर्ड मत करो", "रिकॉर्ड मत कीजिए",
          "record cheyoddu", "record cheyyakandi", "రికార్డ్ చేయొద్దు", "రికార్డ్ చేయకండి"]


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text.lower().replace("’", "'"))
    return "".join(c if c.isalnum() or c == "'" or unicodedata.category(c).startswith("M") else " " for c in text).split()


_SURE, _ENDING = [_tokens(p) for p in SURE], [_tokens(p) for p in ENDING]


def is_name(token: str) -> bool:
    """Scribe, स्क्राइब, స్క్రైబ్ ... but not describe, subscribe or scrub (typhus)."""
    sounds = ("skrb", "skrbs") if token.isascii() else ("skrb", "skrbs", "skrp")  # Tamil has one letter for b and p
    return skeleton(token) in sounds and re.search("[iy]", latin(token).lower()) is not None


def addressed(text: str) -> bool:
    return any(is_name(t) for t in _tokens(text))


def spot(words: list[str], finished: bool = True) -> int | None:
    """Index of the word where a request to stop listening begins, or None. `finished`: no more words will follow."""
    flat = [(t, i) for i, w in enumerate(words) for t in _tokens(w)]
    tokens = [t for t, _ in flat]
    ends = [i for i, w in enumerate(words) if re.search(r"[.?!।]\W*$", w) and (finished or i < len(words) - 1)]
    if finished and words:
        ends.append(len(words) - 1)

    def rest(k: int) -> list[str] | None:
        """The tokens after k in the same sentence, or None while it is still being spoken."""
        end = next((e for e in ends if e >= flat[min(k, len(flat)) - 1][1]), None)
        return None if end is None else [t for t, i in flat[k:] if i <= end]

    for k, token in enumerate(tokens):
        if is_name(token):
            start = flat[k - 1][1] if k and tokens[k - 1] in ("hey", "hi", "ok", "okay", "hello", "hai", "he", "हे", "है", "हाय", "అరే", "హే", "హాయ్", "ஹே", "ಹೇ", "ഹേ", "হে", "હે", "ਹੇ") else flat[k][1]
            near = tokens[k + 1 : k + 9]
            hit = next((j for j, t in enumerate(near) if t in STRONG and (t not in LOOSE or all(x in FILLER or x in ("is", "very") for x in near[:j]))), None)
            if hit is not None and not NOT & set(near[: hit + 2]):
                return start
            after = rest(k + 1)
            if after == [] and k + 1 < len(flat):  # "Hey Scribe. Stop."
                after = rest(k + 2) and [tokens[k + 1], *rest(k + 2)] or (tokens[k + 1 : k + 2] if rest(k + 2) == [] else None)
            if after and WEAK & set(after) and all(t in WEAK | FILLER for t in after):
                return start
        if k and tokens[k - 1] in NOT:  # "don't go private"
            continue
        for p in _SURE:
            if tokens[k : k + len(p)] == p:
                return flat[k][1]
        for p in _ENDING:
            if tokens[k : k + len(p)] == p:
                after = rest(k + len(p))
                if after is not None and all(t in FILLER for t in after):
                    return flat[k][1]
    return None


def mentions_pause(text: str) -> bool:
    return spot(text.split()) is not None
