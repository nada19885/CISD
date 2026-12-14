"""
LLM 1 - atomic fact extraction (shared by ISRA and PT). Extract, never assess.
"""
import json

from .ingest import chunk_blocks
from .llm import complete_json
from .util import excerpt_supported, norm_text, seq_id, tokens

ASSERTION_TYPES = ["reported_current_state", "planned_requirement", "tester_observation",
                   "analyst_assertion", "inferred"]

PT_FACT_TYPES = ["application_scope", "test_observation", "finding", "raw_alert", "rating",
                 "history", "tool", "stakeholder", "policy_reference", "metadata"]


def _vocab_isra():
    from .isra.catalogue import APP_FIELDS, CONTROLS, STRUCTURED_FIELDS
    lines = [f"{f['id']}: {f['q']}" for f in APP_FIELDS]
    lines += [f"{c['id']}: {c['q'][:160]}" for c in CONTROLS]
    lines += [f"{s['id']}: {s['q']}" for s in STRUCTURED_FIELDS]
    lines += ["STAKEHOLDER_<ROLE>: names of business owner, technical owner, server admin, DBA, CISD representative",
              "PROCESS: a business process step or control (use entity = process name)",
              "TECH_OBSERVATION: a technical observation",
              "OTHER_<NAME>: any other relevant attribute"]
    return "\n".join(lines)


ISRA_SYSTEM = """You are LLM 1 (atomic fact extraction) for a bank Information Security Risk Assessment.
Convert SOURCE BLOCKS into individual, reusable, evidence-backed facts. You do NOT judge compliance,
criticality or risk.
Rules:
- One fact = one attribute of one entity with one value. Split compound statements.
- Use the attribute vocabulary below when it fits (exact id); otherwise OTHER_<NAME>.
- Only use information that is explicitly in the blocks. Never invent values.
- Cells shown as <UNANSWERED...> or <UNKNOWN...> are NOT answers: create no fact for them.
- An explicit "No" is a fact (value "No"). Missing information is not "No".
- Distinguish assertion_type: reported_current_state | planned_requirement (e.g. a BRD requirement) |
  tester_observation | analyst_assertion | inferred. A requirement to implement MFA is NOT evidence MFA is implemented.
- Keep environment (Production/UAT/DRC) and population (customers/employees) in `scope` when stated.
- `block_ids` must be ids of the blocks that support the fact; `excerpt` must be copied verbatim (short) from those blocks.
Return {"facts":[{"attribute":str,"entity":str,"value":any,"scope":{"environment":str|null,"population":str|null},
"assertion_type":str,"block_ids":[str],"excerpt":str}]}
ATTRIBUTE VOCABULARY:
"""

PT_SYSTEM = """You are LLM 1 (atomic fact extraction) for a Grey Box Penetration Testing report.
Convert SOURCE BLOCKS into individual evidence-backed facts. You do NOT confirm vulnerabilities or assign ratings.
fact_type is one of: application_scope (name, access, tested URL, IP, environment, dates, mode, type, coverage),
test_observation (observed result, component, conditions, measured values), finding (a vulnerability name reported by
a tester, with its stated verification status), raw_alert (unverified scanner/tool alert), rating (an ORIGINAL
severity/impact/likelihood/DREAD value written in the source, linked to a finding), history (finding reported in a
previous report), tool (a tool actually used), stakeholder (owner/author/reviewer/approval), policy_reference,
metadata (report date, reference number, location).
Rules:
- One fact = one attribute with one value. Use `finding_ref` = the finding name the fact belongs to (for
  test_observation, finding, raw_alert, rating, history).
- Distinguish a general application URL from the URL actually tested; planned from observed.
- Never invent ratings, CVEs, URLs, IPs, dates or tools. <UNANSWERED>/<blank> cells are not answers.
- `block_ids` must be ids of supporting blocks; `excerpt` copied verbatim (short).
Return {"facts":[{"fact_type":str,"attribute":str,"entity":str,"value":any,"finding_ref":str|null,
"verification_status":"confirmed|unconfirmed|unknown"|null,"scope":{"environment":str|null,"target":str|null},
"assertion_type":str,"block_ids":[str],"excerpt":str}]}
"""


def _block_lines(chunk):
    return "\n".join(f"[{b['block_id']}] (doc {b['document_id']}, role {b.get('role', '?')}) {b['text']}" for b in chunk)


def extract_facts(state, blocks, kind, on_progress=None, keep=None):
    """Runs LLM 1 over all readable blocks. Returns (facts, conflicts, meta)."""
    readable = [b for b in blocks if b["kind"] != "pdf_page_unreadable"]
    chunks = chunk_blocks(readable)
    system = ISRA_SYSTEM + _vocab_isra() if kind == "isra" else PT_SYSTEM
    raw_facts, meta = [], []
    for i, chunk in enumerate(chunks):
        ids = {b["block_id"] for b in chunk}
        by_id = {b["block_id"]: b for b in chunk}

        def validate(obj, final=False, ids=ids):
            if not isinstance(obj, dict) or not isinstance(obj.get("facts"), list):
                raise ValueError("top-level object must contain a 'facts' list")
            kept = []
            for f in obj["facts"]:
                if not isinstance(f, dict) or not f.get("attribute"):
                    if final:
                        continue
                    raise ValueError("every fact needs an attribute")
                cited = f.get("block_ids") or []
                cited = [cited] if isinstance(cited, str) else list(cited)
                bad = [x for x in cited if x not in ids]
                if bad and not final:
                    raise ValueError(f"unknown block ids {bad[:3]}; use only ids shown in SOURCE BLOCKS")
                good = [x for x in cited if x in ids]
                if not good:
                    if final:
                        continue  # a fact without valid evidence is never kept
                    raise ValueError(f"fact '{f.get('attribute')}' has no block_ids")
                f["block_ids"] = good
                kept.append(f)
            obj["facts"] = kept

        user = f"SOURCE BLOCKS (chunk {i + 1}/{len(chunks)}):\n{_block_lines(chunk)}"
        obj, m = complete_json("LLM1_FACTS_" + kind.upper(), system, user, validate=validate)
        meta.append(m)
        for f in obj["facts"]:
            text = " ".join(by_id[x]["text"] for x in f["block_ids"])
            f["excerpt_verified"] = excerpt_supported(f.get("excerpt"), text)
            f["document_ids"] = sorted({by_id[x]["document_id"] for x in f["block_ids"]})
            f["roles"] = sorted({by_id[x].get("role", "") for x in f["block_ids"]})
            # read only from images: reviewers check it against the image (OCR can misread characters)
            f["from_ocr"] = all((by_id[x].get("flags") or {}).get("source") == "ocr" for x in f["block_ids"])
            raw_facts.append(f)
        if on_progress:
            on_progress(i + 1, len(chunks))
    facts, conflicts = merge_facts(raw_facts, existing=keep)
    return facts, conflicts, meta


def _key(f):
    scope = f.get("scope") or {}
    return (str(f.get("attribute")).upper(), norm_text(f.get("entity")), norm_text(json.dumps(f.get("value"), default=str)),
            norm_text(scope.get("environment")), f.get("assertion_type"), norm_text(f.get("finding_ref")))


def merge_facts(raw_facts, existing=None):
    """Deduplicates identical assertions (keeping all citations) and groups conflicts."""
    facts = list(existing or [])
    index = {_key(f): f for f in facts}
    for f in raw_facts:
        k = _key(f)
        ev = {"block_ids": f.get("block_ids", []), "excerpt": f.get("excerpt"), "excerpt_verified": f.get("excerpt_verified"),
              "document_ids": f.get("document_ids", []), "from_ocr": bool(f.get("from_ocr"))}
        if k in index:
            index[k]["evidence"].append(ev)
            index[k]["from_ocr"] = bool(index[k].get("from_ocr")) and bool(f.get("from_ocr"))
            continue
        nf = {
            "fact_id": seq_id("F", [x["fact_id"] for x in facts]),
            "attribute": str(f.get("attribute")).upper(),
            "entity": f.get("entity"),
            "value": f.get("value"),
            "scope": f.get("scope") or {},
            "assertion_type": f.get("assertion_type") if f.get("assertion_type") in ASSERTION_TYPES else "reported_current_state",
            "fact_type": f.get("fact_type"),
            "finding_ref": f.get("finding_ref"),
            "verification_status": f.get("verification_status"),
            "roles": f.get("roles", []),
            "evidence": [ev],
            "status": "explicitly_stated" if f.get("excerpt_verified") else "excerpt_unverified",
            "origin": "llm1_extraction",
            "from_ocr": bool(f.get("from_ocr")),
        }
        facts.append(nf)
        index[k] = nf
    # conflicts: same attribute+entity+environment, current-state, different values
    groups = {}
    for f in facts:
        if f["assertion_type"] not in ("reported_current_state", "tester_observation"):
            continue
        g = (f["attribute"], norm_text(f.get("entity")), norm_text((f.get("scope") or {}).get("environment")),
             norm_text(f.get("finding_ref")))
        groups.setdefault(g, []).append(f)
    conflicts = []
    for g, fs in groups.items():
        vals = {norm_text(json.dumps(x["value"], default=str)) for x in fs}
        if len(vals) > 1 and not g[0].startswith(("PROCESS", "TECH_OBSERVATION", "OTHER_")):
            cid = f"C{len(conflicts) + 1:03d}"
            conflicts.append({"conflict_id": cid, "attribute": g[0], "entity": g[1], "fact_ids": [x["fact_id"] for x in fs],
                              "status": "unresolved"})
            for x in fs:
                x["conflict_id"] = cid
    return facts, conflicts


def fact_lines(facts, limit=None):
    out = []
    for f in facts[:limit] if limit else facts:
        sc = f.get("scope") or {}
        env = sc.get("environment") or "-"
        blocks = ",".join(sorted({b for e in f["evidence"] for b in e["block_ids"]}))
        extra = f" finding={f['finding_ref']}" if f.get("finding_ref") else ""
        conflict = f" CONFLICT={f['conflict_id']}" if f.get("conflict_id") else ""
        out.append(f"{f['fact_id']} | {f['attribute']} | entity={f.get('entity')} | value={json.dumps(f['value'], default=str)} | "
                   f"{f['assertion_type']} | env={env}{extra}{conflict} | blocks={blocks}")
    return "\n".join(out)


def retrieve_blocks(blocks, query, k=4, roles=None):
    """Simple lexical retrieval of original blocks for a question (no external service)."""
    q = tokens(query)
    scored = []
    for b in blocks:
        if roles and b.get("role") not in roles:
            continue
        bt = tokens(b["text"])
        if not bt:
            continue
        s = len(q & bt) / (len(q) ** 0.5 * len(bt) ** 0.5 + 1e-9)
        if s > 0:
            scored.append((s, b))
    scored.sort(key=lambda x: -x[0])
    return [b for _, b in scored[:k]]
