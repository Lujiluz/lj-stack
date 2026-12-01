import json
import re

DIGITS = re.compile(r"\d+")
GHSA = re.compile(r"GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}", re.I)


def first_json(text, opener):
    """The first JSON value starting with `opener` that decodes, skipping banner noise."""
    dec, i = json.JSONDecoder(), 0
    while True:
        i = text.find(opener, i)
        if i < 0:
            return None
        try:
            return dec.raw_decode(text, i)[0]
        except ValueError:
            i += 1


def parse_eslint_json(text):
    """Findings from `eslint -f json` as `file: ruleId message`, warnings included, no line numbers."""
    doc = first_json(text, "[")
    if not isinstance(doc, list) or not all(isinstance(f, dict) and "filePath" in f for f in doc):
        return None
    found = set()
    for f in doc:
        for m in f.get("messages") or []:
            rule = m.get("ruleId") or "parse-error"
            found.add(f"{f['filePath']}: {rule} {DIGITS.sub('N', m.get('message', ''))}".rstrip())
    return found


def advisory_id(via):
    """GHSA id from a v2 `via` entry's url, else its numeric source."""
    m = GHSA.search(via.get("url") or "")
    if m:
        return "GHSA-" + m.group(0)[5:].lower()
    return str(via.get("source", "?"))


def parse_npm_audit(text):
    """Advisories from `npm audit --json` (v2) or the older/pnpm `advisories` shape; None if unreadable."""
    doc = first_json(text, "{")
    if not isinstance(doc, dict) or "error" in doc:
        return None
    found = set()
    if isinstance(doc.get("vulnerabilities"), dict):
        for name, v in doc["vulnerabilities"].items():
            for via in (v or {}).get("via") or []:
                if isinstance(via, dict):
                    found.add(f"{name}: {advisory_id(via)}")
        return found
    if isinstance(doc.get("advisories"), dict):
        for key, adv in doc["advisories"].items():
            adv = adv or {}
            gid = adv.get("github_advisory_id") or (GHSA.search(adv.get("url") or "") or [None])[0] or key
            found.add(f"{adv.get('module_name', '?')}: {gid}")
        return found
    return None


FINDING_PARSERS = {
    "eslint-json": parse_eslint_json,
    "npm-audit": parse_npm_audit,
}

COVERAGE_RE = {
    "istanbul-summary": re.compile(r"Statements\s*:\s*(\d+(?:\.\d+)?)%"),
}
