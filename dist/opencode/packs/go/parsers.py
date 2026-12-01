import json
import re

DIGITS = re.compile(r"\d+")
VULN_TEXT = re.compile(r"Vulnerability #\d+: (GO-\d{4}-\d+)")


def json_objects(text):
    """Yield every top-level JSON object in text, skipping non-JSON noise."""
    dec, i = json.JSONDecoder(), 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(obj, dict):
            yield obj
        i = end


def parse_golangci_json(text):
    """Findings from `golangci-lint run --output.json.path=stdout`, keyed without line numbers."""
    found = set()
    for obj in json_objects(text):
        for iss in obj.get("Issues") or []:
            pos = iss.get("Pos") or {}
            found.add(f"{pos.get('Filename', '?')}: {iss.get('FromLinter', '?')} "
                      f"{DIGITS.sub('N', iss.get('Text', ''))}")
    return found


def parse_govulncheck(text):
    """Called vulnerabilities (OSV ids) from govulncheck JSON, or its text output as fallback."""
    found = set()
    for obj in json_objects(text):
        fd = obj.get("finding")
        if isinstance(fd, dict) and fd.get("osv"):
            trace = fd.get("trace") or [{}]
            if trace[0].get("function"):
                found.add(fd["osv"])
    return found or set(VULN_TEXT.findall(text))


FINDING_PARSERS = {
    "golangci-json": parse_golangci_json,
    "govulncheck": parse_govulncheck,
}
