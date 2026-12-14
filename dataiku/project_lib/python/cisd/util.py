import datetime as _dt
import hashlib
import re
import uuid

from .config import PLACEHOLDER_VALUES


def now_iso():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def today_str():
    return _dt.date.today().strftime("%d %b %Y")


def new_id(prefix):
    return f"{prefix}{uuid.uuid4().hex[:10]}"


def seq_id(prefix, existing, width=3):
    """Next sequential id like F001 given an iterable of existing ids."""
    n = 0
    for e in existing:
        m = re.match(rf"^{re.escape(prefix)}(\d+)$", str(e))
        if m:
            n = max(n, int(m.group(1)))
    return f"{prefix}{n + 1:0{width}d}"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_placeholder(v):
    if v is None:
        return True
    s = str(v).strip()
    if not s:
        return True
    return s.lower() in PLACEHOLDER_VALUES


def norm_text(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(s or "").lower())).strip()


def tokens(s):
    return set(t for t in norm_text(s).split() if len(t) > 2)


def similarity(a, b):
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def excerpt_supported(excerpt, text):
    """Loose check that a model-quoted excerpt really occurs in the source text."""
    if not excerpt:
        return False
    e, t = norm_text(excerpt), norm_text(text)
    if not e:
        return False
    if e in t:
        return True
    et = [w for w in e.split() if len(w) > 2]
    if not et:
        return e in t
    hit = sum(1 for w in et if w in t)
    return hit / len(et) >= 0.8


def to_int(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"\d[\d,]*", str(v))
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


YES = {"yes", "y", "true", "implemented", "enabled", "1", "compliant"}
NO = {"no", "n", "false", "not implemented", "disabled", "0", "none"}


def to_yesno(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "Yes" if v else "No"
    s = norm_text(v)
    if not s:
        return None
    if s in YES or s.startswith("yes"):
        return "Yes"
    if s in NO or s.startswith("no ") or s == "no":
        return "No"
    return None


def next_block_number(blocks):
    """Next free block number (B0001, ...). Based on the highest id in use, not the count, so ids stay unique
    after a document (and its blocks) has been removed."""
    nums = [int(str(b.get("block_id"))[1:]) for b in blocks
            if str(b.get("block_id", "")).startswith("B") and str(b.get("block_id"))[1:].isdigit()]
    return max(nums or [0]) + 1
