"""Engine-neutral known-item recall scoring and phrase validation."""

from itertools import islice, pairwise
import re


WORD = r"[^\W_]+(?:['’][^\W_]+)*"
PHRASE_RUN = re.compile(rf"(?<!\w){WORD}(?: +{WORD})*(?!\w)")
HEX = re.compile(r"[a-f0-9]{8,}", re.IGNORECASE)
UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)
STOPWORDS = frozenset("""
a about above after again all am an and any are as at be because been before
being below between both but by can could did do does doing down during each
few for from further had has have having he her here hers him his how i if in
into is it its just me more most my no nor not now of off on once only or other
our out over own same she should so some such than that the their them then
there these they this those through to too under until up very was we were
what when where which while who whom why will with would you your
""".split())


def phrase_is_clean(phrase):
    """Check the phrase itself. Seed extraction enforces source word boundaries."""
    if not PHRASE_RUN.fullmatch(phrase) or HEX.search(phrase) or UUID.search(phrase):
        return False
    words = phrase.casefold().split()
    if not 4 <= len(words) <= 9:
        return False
    if any(left == right for left, right in pairwise(words)):
        return False
    # A phrase that starts or ends on a stopword or starts with a digit is a fragment of a sentence, not something
    # anyone would search for ("tokens column and its", "6 heretic on llama"; first seed, 2026-12-05).
    if words[0] in STOPWORDS or words[-1] in STOPWORDS or words[0][0].isdigit():
        return False
    digits = sum(char.isdigit() for char in phrase)
    letters = sum(char.isalpha() for char in phrase)
    if digits and (digits >= letters / 2 or
                   sum(any(c.isdigit() for c in word) for word in words) >= len(words) / 2):
        return False
    return sum(word in STOPWORDS for word in words) <= len(words) / 2


def hit_at_k(results, expect, k=5):
    """Return whether any of the first k ranked document IDs is expected."""
    expected = set(expect)
    return any(document in expected for document in islice(results, k))


def recall(hits, probes):
    """Compute the fraction of probes with a hit."""
    return hits / probes if probes else 0.0
