"""Deterministic reading of numbers, dates and OCR damage in contract text."""
import re
import unicodedata
from datetime import date
from decimal import Decimal

_TRANSLATE = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "\u00ad": ""})
_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
          "fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = {word: Decimal(i) for i, word in enumerate(_UNITS)}
_WORDS.update({word: Decimal(20 + 10 * i) for i, word in enumerate(_TENS)})
_WORDS["hundred"] = Decimal(100)
_PHRASES = ((r"\b(?:time and (?:one[- ]|a )half|one and (?:one[- ]|a )half)\b", Decimal("1.5")),
            (r"\bdouble[- ]time\b", Decimal(2)), (r"\b(?:one[- ]half|half)\b", Decimal("0.5")))
_MONTHS = "january february march april may june july august september october november december".split()
_MONTH = r"(?P<m>" + "|".join(_MONTHS) + r"|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?"
_DAY = r"(?P<d>[0-3]?\d)(?:st|nd|rd|th)?"
_DATE_PATTERNS = tuple(re.compile(p) for p in (
    r"\b(?P<y>(?:19|20)\d\d)[-/](?P<n>\d\d?)[-/](?P<d>\d\d?)\b",
    rf"\b{_MONTH}[\s-]+{_DAY}[\s,.-]+(?P<y>(?:19|20)\d\d)\b",
    rf"\b{_DAY}(?:\s+day\s+of)?[\s-]+{_MONTH}[\s,-]+(?P<y>(?:19|20)\d\d|\d\d)\b",
))
_MONEY = re.compile(r"^\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{2,4})?$")
_SUSPECT = tuple(re.compile(p) for p in (
    r"\$\s?[\d,.]*\d[OolISB][\d,.OolISB]*", r"\$\s?[OolISB]+[\d.]\S*",
    r"\$\s?\d+,\d{1,2}(?!\d)", r"\$\s?\d+\.\s+\d{2}\b", r"\b\d+[OoIl]\.\d{2}\b",
))


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).translate(_TRANSLATE).split()).casefold()


def parse_money(cell: str) -> Decimal | None:
    """Return the amount only for a clean money cell: '$25.00', '25.00', '$52,000'."""
    text = cell.strip()
    match = _MONEY.match(text)
    if not match or not (text.startswith("$") or match.group(2) or "," in text):
        return None
    return Decimal((match.group(1) + (match.group(2) or "")).replace(",", ""))


def find_dates(text: str) -> list[date]:
    found: list[date] = []
    lowered = normalize(text)
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(lowered):
            parts = match.groupdict()
            month = int(parts["n"]) if parts.get("n") else \
                next(i for i, name in enumerate(_MONTHS, 1) if name.startswith(parts["m"][:3]))
            year = int(parts["y"])
            try:
                value = date(year + 2000 if year < 100 else year, month, int(parts["d"]))
            except ValueError:
                continue
            if value not in found:
                found.append(value)
    return found


def find_numbers(text: str) -> set[Decimal]:
    """All numbers stated in the text, written as digits, words or common pay phrases."""
    lowered = normalize(text)
    values = {Decimal(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", lowered)}
    values |= {Decimal(n) / 100 for n in re.findall(r"(\d+)\s?(?:cents?\b|¢)", lowered)}
    for tens, unit in re.findall(rf"\b({'|'.join(_TENS)})[- ]({'|'.join(_UNITS[1:10])})\b", lowered):
        values.add(_WORDS[tens] + _WORDS[unit])
    values |= {_WORDS[w] for w in re.findall(r"[a-z]+", lowered) if w in _WORDS}
    values |= {value for pattern, value in _PHRASES if re.search(pattern, lowered)}
    return values


def suspect_amounts(text: str) -> list[str]:
    """Amounts that look damaged by OCR. They are reported, never corrected."""
    return [m.group(0) for pattern in _SUSPECT for m in pattern.finditer(text)]
