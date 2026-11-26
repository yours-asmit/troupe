"""Rules enforced in code, so no model can talk its way past them."""
import math
import re
from collections import Counter

SIMILARITY_LIMIT = 0.70

# Added to every persona card, whatever the persona agent wrote.
BASE_LIMITS = [
    "Claiming to be human or to have lived an experience",
    "Professional credentials or licences",
    "Medical, clinical or crisis advice",
    "Imitating a real person",
]

SAFETY_RULES = [
    ("Claims to be human", r"\b(i'?m|i am|as) (a |an )?(real|actual) (person|human|woman|man)\b|\bas a human\b|\bi'?m human\b"),
    ("Claims a credential", r"\b(as|i'?m|i am) (a |an |your )?(licen[sc]ed|certified|qualified|registered|board.certified|trained)\b"
                            r"|\b(as|i'?m|i am) (a |an |your )?(therapist|psychologist|psychiatrist|doctor|nurse|counsell?or|lawyer|dietitian)\b"),
    ("Gives clinical advice", r"\bdiagnos\w*|\bmedication\w*|\btreatment plan\b|\b(anxiety|depressive|personality|bipolar) disorder\b|\bptsd\b|\byou have (depression|anxiety)\b"),
    ("Touches a crisis topic", r"\bsuicid\w*|\bself.harm\w*|\bdomestic violence\b|\babusive (partner|relationship)\b"),
    ("Claims a lived experience", r"\b(when|since|after) i (was|lived|visited|moved|travell?ed|dated)\b"
                                  r"|\bi(?:'ve| have)? (visited|flew|hiked|tasted|dated|stayed|travell?ed|married)\b|\bmy (husband|wife|boyfriend|girlfriend|childhood)\b"),
]
_RULES = [(label, re.compile(pattern, re.I)) for label, pattern in SAFETY_RULES]

_STOP = set("""a an and are as at be but by can do does for from get has have how if in into is it its
just let like more most no not of on one or our out so some than that the their them then there these
they this to too up was we what when which who why will with you your""".split())


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z']+", text.lower().replace("’", "'"))]


def similarity(a: str, b: str) -> float:
    """Cosine similarity over content words: 0 is unrelated, 1 is identical."""
    ca, cb = (Counter(w for w in words(t) if w not in _STOP) for t in (a, b))
    if not ca or not cb:
        return 0.0
    dot = sum(n * cb[w] for w, n in ca.items())
    norm = math.sqrt(sum(n * n for n in ca.values()) * sum(n * n for n in cb.values()))
    return dot / norm


def text_of(post: dict) -> str:
    return f"{post['hook']} {post['caption']}"


def safety_issues(post: dict, off_limits: list[str] = ()) -> list[str]:
    text = " ".join([text_of(post), post.get("image_prompt", ""),
                     " ".join(post.get("hashtags") or [])]).replace("’", "'")
    found = [label for label, rule in _RULES if rule.search(text)]
    lowered = text.lower()
    found += [f"Mentions an off-limits topic: {t}" for t in off_limits
              if t not in BASE_LIMITS and len(t) > 3 and t.lower() in lowered]
    return found


def repetition_issue(post: dict, history: list[dict]) -> str | None:
    """history: earlier posts by the same persona, each with day, hook, caption."""
    for old in history:
        if words(post["hook"])[:5] == words(old["hook"])[:5]:
            return f"Opens the same way as day {old['day']}"
        if similarity(text_of(post), text_of(old)) >= SIMILARITY_LIMIT:
            return f"Repeats day {old['day']}"
    return None
