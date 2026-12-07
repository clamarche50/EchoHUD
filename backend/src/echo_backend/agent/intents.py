"""Standalone bilingual commands with unambiguous local actions."""

import re


def _spoken_numbers() -> dict[str, int]:
    small = [
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
    ]
    french = [
        "zéro",
        "un",
        "deux",
        "trois",
        "quatre",
        "cinq",
        "six",
        "sept",
        "huit",
        "neuf",
        "dix",
        "onze",
        "douze",
        "treize",
        "quatorze",
        "quinze",
        "seize",
    ] + ["dix sept", "dix huit", "dix neuf"]
    values = {word: n for words in (small, french) for n, word in enumerate(words)}
    values.update({"a": 1, "an": 1, "une": 1})
    for n, ten in enumerate(
        ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"), 2
    ):
        values[ten] = 10 * n
        for digit in range(1, 10):
            values[ten + " " + small[digit]] = n * 10 + digit
    for n, fr_ten in (
        (20, "vingt"),
        (30, "trente"),
        (40, "quarante"),
        (50, "cinquante"),
        (60, "soixante"),
        (80, "quatre vingt"),
    ):
        values[fr_ten] = n
        for digit in range(1, 20 if n in {60, 80} else 10):
            values[fr_ten + (" et " if digit in {1, 11} and n != 80 else " ") + french[digit]] = (
                n + digit
            )
    return values


SPOKEN_NUMBERS = _spoken_numbers()


def countdown_seconds(prompt: str) -> int | None:
    """Recognize a standalone timer command; leave compound requests to the planner."""
    text = prompt.strip(" .!?").casefold().replace("’", "'")
    text = re.sub(r",?\s*(?:please|s'il te plaît)$", "", text)
    text = re.sub(r"^(?:please |peux-tu )?", "", text)
    text = re.sub(
        r"^(?:(?:start|set(?: up)?|démarre|lance|mets|règle|fais|i need) )?"
        r"(?:(?:a|an|the|my|un|une|mon|ma|le|la) )?",
        "",
        text,
    )

    noun = r"(?:count ?down(?: timer)?|timer|minuteur|minuterie|décompte)"
    match = re.fullmatch(noun + r"\s+(?:for |of |de |pour |d')?(.+)", text)
    if not match:
        match = re.fullmatch(r"(.+?)\s+" + noun, text)
    if not match:
        return None
    phrase = match[1].replace("-", " ")
    units = r"(seconds?|secs?|secondes?|minutes?|mins?|hours?|hrs?|heures?)"
    phrase = re.sub(r"\b(?:a|une) minute (?:and a half|et demie)\b", "1 minute 30 seconds", phrase)
    phrase = re.sub(
        r"\b(?:an|une) (?:hour|heure) (?:and a half|et demie)\b", "1 hour 30 minutes", phrase
    )
    parts = re.fullmatch(
        r"(.+?)\s*" + units + r"(?:\s+(?:and |et )?(.+?)\s*" + units + r")?", phrase
    )
    if not parts:
        return None
    seconds = 0
    for raw, unit in (parts.group(1, 2), parts.group(3, 4)):
        if raw is None:
            continue
        value = int(raw) if re.fullmatch(r"\d{1,5}", raw) else SPOKEN_NUMBERS.get(raw)
        if value is None:
            return None
        seconds += value * {"s": 1, "m": 60, "h": 3600}[unit[0]]
    return seconds if 1 <= seconds <= 86400 else None


def selection_rewrite(prompt: str) -> bool:
    request = prompt.strip().casefold().rstrip(".!?")
    words = re.findall(r"[\w]+", request)
    rewrite_words = set(
        [
            "shorten",
            "condense",
            "rewrite",
            "make",
            "reformule",
            "réécris",
            "raccourcis",
            "rends",
            "condenser",
            "peux",
            "tu",
            "le",
            "mon",
            "ma",
            "la",
            "les",
            "texte",
            "passage",
            "que",
            "j",
            "ai",
            "sélectionné",
            "surligné",
            "sélection",
            "plus",
            "de",
            "façon",
            "manière",
            "concise",
            "concis",
            "brièvement",
            "the",
            "my",
            "current",
            "selection",
            "selected",
            "highlighted",
            "text",
            "passage",
            "paragraph",
            "i",
            "have",
            "in",
            "fewer",
            "words",
            "more",
            "concisely",
            "please",
        ]
    )
    if (
        words
        and words[0]
        in {
            "shorten",
            "condense",
            "rewrite",
            "make",
            "reformule",
            "réécris",
            "raccourcis",
            "rends",
            "peux",
        }
        and set(words) <= rewrite_words
        and bool(
            set(words)
            & {"selected", "highlighted", "sélection", "sélectionné", "surligné", "selection"}
        )
    ):
        return True
    if re.fullmatch(
        r"(?:reformule|réécris) (?:le|mon) (?:texte|passage) sélectionné"
        r"(?: (?:de façon|de manière) (?:concise|claire|formelle))?",
        request,
    ):
        return True
    return bool(
        re.fullmatch(
            r"(?:(?:hey[,]? )?jarvis[,]? )?(?:(?:can|could|would) you )?(?:please )?"
            r"(?:make|rewrite|rephrase|edit|polish) "
            r"(?:(?:the|my|this|that) (?:selected|highlighted) (?:text|paragraph|passage|sentence)"
            r"|(?:the |my )?selection|(?:this|that) (?:text|paragraph|passage|sentence))"
            r"(?: (?:sound |feel |read |a (?:little|bit) |more |to be |to sound )*"
            r"(?:friendly|friendlier|professional|polite|clearer|shorter|concisely|concise|formal|casual))?"
            r"(?:,? please)?",
            request,
        )
    )


def registered_check(prompt: str) -> str | None:
    """Keep the supplied project identity when a standalone registered check is requested."""
    text = prompt.strip().rstrip(".!?").replace("’", "'")
    target = r"(?P<project>[\w][\w.-]{0,79})"
    patterns = (
        rf"(?:please )?(?:run|launch|execute) {target}'s (?:configured|registered) project check",
        rf"(?:ask me before running|run|launch|execute) the (?:registered|configured) "
        rf"(?:project )?check (?:on|for) {target}",
        rf"demande mon accord pour (?:le check|la vérification) (?:d'|du projet ){target}",
        rf"{target} project, (?:run|lance) (?:the |la commande )?check",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match:
            return match["project"]
    return None


def dictated_note(prompt: str) -> str | None:
    """Preserve exactly the body following an explicitly dictated note header."""
    match = re.fullmatch(
        r"(?:save (?:a|this) note(?: (?:containing exactly|verbatim))?|record this exact note|"
        r"write down exactly|(?:note|enregistre une note contenant|save cette note) exactement|"
        r"(?:écris|ajoute|mémorise) (?:dans mes notes|une note|la note suivante|cette note))"
        r"\s*:\s*(\S[\s\S]*)",
        prompt.strip(),
        re.I,
    )
    return match[1] if match else None
