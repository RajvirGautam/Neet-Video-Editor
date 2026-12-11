"""Hinglish on screen: the script's own words, in Roman letters (the user's call, 11 Dec 2026).

The team often types the script in Devanagari (HeyGen reads it better). On screen the reel wants Hinglish in
Poppins Bold, the way students type: "Aaj ke is chhote se learning session mein aapka swagat hai!". So every
caption word and every card is spelled in Roman letters. The WORDS never change; only the letters they are
written in. English words written in Devanagari get their English spelling (कॉन्सेप्ट -> concept).

`roman(word)` uses the word list first (common Hindi words the Hinglish way, English loanwords, NEET terms),
then a letter-by-letter reading with the usual schwa rules (समझते -> samajhte, करना -> karna). The headless
editor reads the captions after `av plan` and fixes any spelling that reads oddly (only the spelling).
"""
from __future__ import annotations

import re

# ── the word list: Devanagari -> how a student types it ───────────────────────
WORDS = {
    # Hindi, everyday
    "आज": "aaj", "के": "ke", "की": "ki", "का": "ka", "को": "ko", "में": "mein", "मैं": "main", "है": "hai",
    "हैं": "hain", "हो": "ho", "हूँ": "hoon", "हूं": "hoon", "था": "tha", "थी": "thi", "थे": "the", "और": "aur",
    "या": "ya", "भी": "bhi", "ही": "hi", "तो": "toh", "कि": "ki", "जो": "jo", "से": "se", "पर": "par", "ये": "ye",
    "यह": "yeh", "वह": "woh", "वो": "woh", "इस": "is", "उस": "us", "इसे": "ise", "उसे": "use", "इसका": "iska",
    "इसकी": "iski", "इसके": "iske", "उसका": "uska", "उसकी": "uski", "उसके": "uske", "इन": "in", "उन": "un",
    "आप": "aap", "आपका": "aapka", "आपकी": "aapki", "आपके": "aapke", "आपको": "aapko", "हम": "hum", "हमें": "humein",
    "हमारा": "hamara", "हमारी": "hamari", "हमारे": "hamare", "तुम": "tum", "तुम्हें": "tumhe", "मुझे": "mujhe",
    "मेरा": "mera", "मेरी": "meri", "मेरे": "mere", "अपना": "apna", "अपनी": "apni", "अपने": "apne",
    "एक": "ek", "दो": "do", "तीन": "teen", "चार": "chaar", "पांच": "paanch", "पाँच": "paanch", "छह": "chhah",
    "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das", "पहला": "pehla", "पहली": "pehli", "दूसरा": "doosra",
    "दूसरी": "doosri", "तीसरा": "teesra", "नहीं": "nahi", "नही": "nahi", "ना": "na", "न": "na", "हाँ": "haan",
    "हां": "haan", "क्या": "kya", "क्यों": "kyun", "कैसे": "kaise", "कैसा": "kaisa", "कैसी": "kaisi", "कब": "kab",
    "कहाँ": "kahan", "कहां": "kahan", "कौन": "kaun", "कितना": "kitna", "कितनी": "kitni", "कितने": "kitne",
    "सब": "sab", "सबसे": "sabse", "सबको": "sabko", "बहुत": "bahut", "अब": "ab", "फिर": "phir", "यहाँ": "yahan",
    "यहां": "yahan", "वहाँ": "wahan", "वहां": "wahan", "लिए": "liye", "लिये": "liye", "साथ": "saath", "बात": "baat",
    "बातें": "baatein", "समझ": "samajh", "समझते": "samajhte", "समझिए": "samjhiye", "समझो": "samjho",
    "समझना": "samajhna", "समझाता": "samjhata", "देखो": "dekho", "देखिए": "dekhiye", "देखते": "dekhte",
    "ध्यान": "dhyan", "दीजिए": "dijiye", "दो!": "do!", "करो": "karo", "करें": "karein", "करना": "karna",
    "करते": "karte", "करता": "karta", "करती": "karti", "करके": "karke", "किया": "kiya", "होता": "hota",
    "होती": "hoti", "होते": "hote", "होगा": "hoga", "होगी": "hogi", "होंगे": "honge", "जाइए": "jaiye",
    "आइए": "aaiye", "चलिए": "chaliye", "चलो": "chalo", "बताइए": "bataiye", "बताता": "batata", "बताते": "batate",
    "आसान": "aasaan", "आसानी": "aasaani", "भाषा": "bhasha", "स्वागत": "swagat", "छोटे": "chhote", "छोटा": "chhota",
    "छोटी": "chhoti", "बड़ा": "bada", "बड़े": "bade", "बड़ी": "badi", "नया": "naya", "नई": "nayi", "नए": "naye",
    "कुछ": "kuch", "सीखने": "seekhne", "सीखो": "seekho", "सीखें": "seekhein", "तैयार": "taiyaar", "रोचक": "rochak",
    "सवाल": "sawaal", "सवालों": "sawaalon", "जवाब": "jawaab", "याद": "yaad", "रखो": "rakho", "रखना": "rakhna",
    "रखिए": "rakhiye", "ज़रूरी": "zaroori", "जरूरी": "zaroori", "सही": "sahi", "गलत": "galat", "ग़लत": "galat",
    "मतलब": "matlab", "यानी": "yaani", "जैसे": "jaise", "ऐसे": "aise", "वैसे": "waise", "दिमाग": "dimaag",
    "तरीका": "tarika", "तरीके": "tarike", "पहले": "pehle", "बाद": "baad", "हर": "har", "ज्यादा": "zyada",
    "ज़्यादा": "zyada", "कम": "kam", "अगर": "agar", "लेकिन": "lekin", "क्योंकि": "kyunki", "इसलिए": "isliye",
    "चाहिए": "chahiye", "सकते": "sakte", "सकता": "sakta", "सकती": "sakti", "रहे": "rahe", "रहा": "raha",
    "रही": "rahi", "गया": "gaya", "गई": "gayi", "गए": "gaye", "दिया": "diya", "मिलेगा": "milega",
    "मिलेंगे": "milenge", "मिलता": "milta", "बच्चों": "bachchon", "बच्चे": "bachche", "दोस्तों": "doston",
    "नमस्ते": "namaste", "नमस्कार": "namaskar", "धन्यवाद": "dhanyavaad", "शुरू": "shuru", "खत्म": "khatam",
    "पूरा": "poora", "पूरी": "poori", "पूरे": "poore", "अंदर": "andar", "बाहर": "bahar", "ऊपर": "upar",
    "नीचे": "neeche", "चीज़": "cheez", "चीज": "cheez", "चीजें": "cheezein", "चीज़ें": "cheezein", "ताकि": "taaki",
    "उत्तर": "uttar", "प्रश्न": "prashn", "अध्याय": "adhyay", "परीक्षा": "pariksha", "पक्के": "pakke",
    "पक्का": "pakka", "हमेशा": "hamesha", "कभी": "kabhi", "सिर्फ": "sirf", "सिर्फ़": "sirf", "बस": "bas",
    "मैंने": "maine", "आपने": "aapne", "उसने": "usne", "इसमें": "ismein", "उसमें": "usmein", "जब": "jab",
    "तब": "tab", "अच्छा": "achha", "अच्छी": "achhi", "अच्छे": "achhe", "ठीक": "theek", "दिन": "din",
    "साल": "saal", "समय": "samay", "वक्त": "waqt", "वक़्त": "waqt", "गलती": "galti", "गलतियाँ": "galtiyaan",
    "मेहनत": "mehnat", "सफलता": "safalta", "आइये": "aaiye", "मिलकर": "milkar", "जानते": "jaante",
    "जानिए": "jaaniye", "पता": "pata", "लगता": "lagta", "लगेगा": "lagega", "बिल्कुल": "bilkul", "सच": "sach",
    "दूर": "door", "पास": "paas", "जल्दी": "jaldi", "धीरे": "dheere", "ज़ोर": "zor", "जोर": "zor", "उदाहरण": "udaharan",
    "नियम": "niyam", "सूत्र": "sutra", "बल": "bal", "ऊर्जा": "urja", "गति": "gati", "वेग": "veg", "द्रव्यमान": "dravyamaan",
    "कोशिका": "koshika", "पौधे": "paudhe", "पौधों": "paudhon", "जीव": "jeev", "शरीर": "shareer", "खून": "khoon",
    "पानी": "paani", "हवा": "hawa", "रोशनी": "roshni", "प्रकाश": "prakash", "गर्मी": "garmi", "ठंडा": "thanda",
    # English words written in Devanagari
    "लर्निंग": "learning", "सेशन": "session", "कॉन्सेप्ट": "concept", "कांसेप्ट": "concept", "कॉन्सेप्ट्स": "concepts",
    "नीट": "NEET", "फिजिक्स": "Physics", "फ़िज़िक्स": "Physics", "फिज़िक्स": "Physics", "केमिस्ट्री": "Chemistry",
    "बायोलॉजी": "Biology", "बॉटनी": "Botany", "जूलॉजी": "Zoology", "क्वेश्चन": "question", "क्वेश्चंस": "questions",
    "एग्जाम": "exam", "एग्ज़ाम": "exam", "टॉपिक": "topic", "टॉपिक्स": "topics", "चैप्टर": "chapter",
    "फॉर्मूला": "formula", "फ़ॉर्मूला": "formula", "न्यूमेरिकल": "numerical", "ट्रिक": "trick", "ट्रिक्स": "tricks",
    "टेस्ट": "test", "मार्क्स": "marks", "रिवीजन": "revision", "रिवीज़न": "revision", "नोट्स": "notes",
    "स्टूडेंट्स": "students", "स्टूडेंट": "student", "टीचर": "teacher", "क्लास": "class", "बोर्ड": "board",
    "स्मार्ट": "smart", "ऐप": "app", "एप": "app", "एआई": "AI", "ऑनलाइन": "online", "वीडियो": "video",
    "लाइक": "like", "शेयर": "share", "सेव": "save", "फॉलो": "follow", "फ़ॉलो": "follow", "कमेंट": "comment",
    "लिंक": "link", "बायो": "bio", "सिलेबस": "syllabus", "पेपर": "paper", "मोमेंटम": "momentum", "फोर्स": "force",
    "एनर्जी": "energy", "वेलोसिटी": "velocity", "ग्रेविटी": "gravity", "करंट": "current", "वोल्टेज": "voltage",
    "न्यूटन": "Newton", "लॉ": "law", "सेल": "cell", "डीएनए": "DNA", "आरएनए": "RNA", "प्रोटीन": "protein",
    "एंजाइम": "enzyme", "रिएक्शन": "reaction", "बॉन्ड": "bond", "एटम": "atom", "मॉलिक्यूल": "molecule",
    "इलेक्ट्रॉन": "electron", "प्रोटॉन": "proton", "न्यूट्रॉन": "neutron", "ऑर्बिटल": "orbital", "एनसीईआरटी": "NCERT",
    "पीवाईक्यू": "PYQ", "जीपीटी": "GPT", "नीटजीपीटी": "NEETGPT", "अरिविहान": "Arivihan", "मॉक": "mock",
    "रैंक": "rank", "टॉपर": "topper", "टॉपर्स": "toppers", "स्ट्रेटेजी": "strategy", "प्रैक्टिस": "practice",
    "डाउट": "doubt", "डाउट्स": "doubts", "मेंटरशिप": "mentorship", "रिजल्ट": "result", "सिंपल": "simple",
    "इज़ी": "easy", "इजी": "easy", "बेसिक": "basic", "बेसिक्स": "basics", "डायग्राम": "diagram", "ग्राफ": "graph",
    "यूनिट": "unit", "डायमेंशन": "dimension", "वेक्टर": "vector", "स्केलर": "scalar", "एक्सेलरेशन": "acceleration",
    "फ्रिक्शन": "friction", "प्रेशर": "pressure", "टेम्परेचर": "temperature", "हीट": "heat", "वेव": "wave",
    "लाइट": "light", "लेंस": "lens", "मिरर": "mirror", "रे": "ray", "ऑप्टिक्स": "optics", "मैग्नेट": "magnet",
    "फील्ड": "field", "चार्ज": "charge", "कैपेसिटर": "capacitor", "रेजिस्टेंस": "resistance", "सर्किट": "circuit",
    "थर्मोडायनामिक्स": "thermodynamics", "ओके": "okay", "हेलो": "hello", "हाय": "hi", "सर": "Sir", "मैम": "Ma'am",
    "मैडम": "Madam", "गौरव": "Gaurav", "प्रिंस": "Prince", "बैच": "batch", "कोर्स": "course", "फ्री": "free",
    "डेली": "daily", "प्लान": "plan", "टाइम": "time", "टार्गेट": "target", "स्कोर": "score", "इम्पोर्टेन्ट": "important",
    "इंपॉर्टेंट": "important", "इम्पोर्टेंट": "important", "पॉइंट": "point", "पॉइंट्स": "points", "की-वर्ड": "keyword",
    "ट्रैप": "trap", "मिस्टेक": "mistake", "मिस्टेक्स": "mistakes", "शॉर्टकट": "shortcut", "रीजन": "reason",
    "फैक्ट": "fact", "रियल": "real", "लाइफ": "life", "एग्जाम्पल": "example", "एग्ज़ाम्पल": "example",
    "इक्वेशन": "equation", "वैल्यू": "value", "आंसर": "answer", "ऑप्शन": "option", "ऑप्शंस": "options",
    "कोटा": "Kota", "इंडिया": "India",
}

CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
        "ष": "sh", "स": "s", "ह": "h", "ळ": "l"}
NUKTA = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "फ": "f", "ड": "d", "ढ": "dh", "य": "y"}
PRE_NUKTA = {"क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "फ़": "f", "ड़": "d", "ढ़": "dh", "य़": "y"}
MATRA = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
         "ॉ": "o", "ॅ": "e", "ॆ": "e", "ॊ": "o"}
VOWEL = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o",
         "औ": "au", "ऑ": "o", "ऍ": "e"}
DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
DEV = re.compile(r"[ऀ-ॿ]")
EDGE = re.compile(r"^([\"'“”‘’(\[]*)(.*?)([\"'“”‘’)\],.;:!?।—–-]*)$", re.S)


def _units(w: str) -> list[list]:
    """[consonant or '', vowel or None (inherent a), nasal] per syllable."""
    out: list[list] = []
    i = 0
    while i < len(w):
        ch = w[i]
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if ch in PRE_NUKTA or (ch in CONS and nxt == "़"):
            c = PRE_NUKTA.get(ch) or NUKTA.get(ch, CONS[ch])
            i += 2 if nxt == "़" else 1
            out.append([c, None, ""])
            continue
        if ch in CONS:
            out.append([CONS[ch], None, ""])
        elif ch in MATRA and out:
            out[-1][1] = MATRA[ch]
        elif ch == "्" and out:
            out[-1][1] = ""
        elif ch in "ंँ" and out:
            out[-1][2] = "n"
        elif ch == "ः" and out:
            out[-1][2] = "h"
        elif ch in VOWEL:
            out.append(["", VOWEL[ch], ""])
        elif ch == "़":
            pass
        else:
            out.append([ch, "", ""])
        i += 1
    return out


def _read(w: str) -> str:
    """Letter by letter, with the schwa dropped where Hindi drops it."""
    u = _units(w)
    if not u:
        return w
    inherent = [x[1] is None for x in u]
    vowel = ["a" if x[1] is None else x[1] for x in u]
    # the last inherent a goes (कम -> kam), unless the word is one letter or ends in a cluster (मित्र -> mitra)
    n = len(u)
    if inherent[-1] and n > 1 and not (n >= 2 and u[-2][1] == "" and u[-2][0]):
        vowel[-1] = ""
    # inside the word: V C a C V -> drop the a (समझते -> samajhte), right to left
    for i in range(n - 2, 0, -1):
        if inherent[i] and u[i][0] and vowel[i - 1] and u[i + 1][0] and vowel[i + 1] and not u[i][2]:
            vowel[i] = ""
    if n >= 3 and u[-1][0] == "y" and vowel[-1] == "" and vowel[-2] == "ee":
        vowel[-2], vowel[-1] = "i", "a"                     # चुंबकीय -> chumbakiya
    s = []
    for i, (c, _, nas) in enumerate(u):
        v = vowel[i]
        if not c and v in ("e", "ee", "i") and s and s[-1][-1:] in "aeiou":   # आइए -> aaiye, नई -> nai
            v = {"e": "ye", "ee": "i", "i": "i"}[v]
        if v == "aa" and i == n - 1 and n > 1:
            v = "a"                                         # भाषा -> bhasha, not bhaashaa
        if v == "ee" and i == n - 1:
            v = "i"
        if v == "oo" and i == n - 1:
            v = "u"
        if nas == "n":
            nxt = u[i + 1][0] if i + 1 < n else ""
            nas = "m" if nxt[:1] in ("p", "b", "m") else "n"
            if i == n - 1 and v == "e":                     # में -> mein
                v, nas = "ei", "n"
        s.append(c + v + nas)
    return "".join(s)


def roman(word: str) -> str:
    """One word of the script in Hinglish letters; Roman words pass as typed."""
    if not word or not DEV.search(word):
        return word
    m = EDGE.match(word)
    lead, core, tail = (m.group(1), m.group(2), m.group(3)) if m else ("", word, "")
    tail = tail.replace("।", ".")
    if "-" in core:
        return lead + "-".join(roman(p) for p in core.split("-")) + tail
    core = core.translate(DIGITS)
    out = WORDS.get(core) or WORDS.get(core.replace("़", "")) or _read(core)
    return lead + out + tail


def text(s: str) -> str:
    """A line (a heading, a card) in Hinglish, word by word, the first letter of each sentence a capital."""
    if not s or not DEV.search(s):
        return s
    words = s.split()
    out, cap = [], True
    for w in words:
        r = roman(w)
        if cap and r[:1].islower():
            r = r[:1].upper() + r[1:]
        out.append(r)
        cap = bool(re.search(r"[.!?।]$", w))
    return " ".join(out)


def caption_words(words: list[dict]) -> list[str]:
    """The caption spelling of each word of the word clock: Hinglish, a capital after each sentence's end."""
    out, cap = [], True
    for w in words:
        r = roman(w["w"])
        if cap and DEV.search(w["w"]) and r[:1].islower():
            r = r[:1].upper() + r[1:]
        out.append(r)
        cap = bool(w.get("end"))
    return out
