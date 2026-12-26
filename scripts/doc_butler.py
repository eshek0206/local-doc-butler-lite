#!/usr/bin/env python3
"""Local Doc Butler — private document Q&A and field extraction for small
local models. Zero dependencies (Python standard library only).

Pipeline: documents (txt/md/csv/json/pdf/docx) -> text -> in-memory
Context Firewall index (chunk + term scoring, no persistent copy of your
documents) -> only matching windows go to the local model -> answers must
carry verbatim evidence, verified by code; anything unverified is flagged
needs_review instead of pretending to be correct.

Principle: code does correctness, the model only judges.

Usage:
  doc_butler.py check
  doc_butler.py ask <folder> "<question>"
  doc_butler.py extract <folder> --fields date,amount,company
  doc_butler.py classify <folder> --labels invoice,contract,other

Environment:
  OLLAMA_HOST_URL   default http://localhost:11434
  DOC_BUTLER_MODEL  default qwen3:8b
  DOC_BUTLER_EDITION  lite | pro   (default pro in this prototype build;
                      lite = text files only, ask only)
"""
import argparse, csv, json, os, re, sys, time, urllib.request, zipfile, zlib
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

OLLAMA = os.environ.get("OLLAMA_HOST_URL", "http://localhost:11434").rstrip("/")
MODEL = os.environ.get("DOC_BUTLER_MODEL", "qwen3:8b")
EDITION = os.environ.get("DOC_BUTLER_EDITION", "lite").lower()
TEXT_EXTS = {".txt", ".md", ".csv", ".json"}
PRO_EXTS = TEXT_EXTS | {".pdf", ".docx"}
MAX_CHARS = 60000
CHUNK = 800


def exts():
    return TEXT_EXTS if EDITION == "lite" else PRO_EXTS


# ---------- model ----------
def ask_model(prompt, timeout=600):
    body = json.dumps({"model": MODEL, "stream": False, "think": False,
                       "keep_alive": "10m",
                       "options": {"temperature": 0.1, "num_ctx": 32768,
                                   "num_predict": 600},
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())["message"]["content"].strip()


def parse_json(text):
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e < 0:
        return None
    try:
        return json.loads(text[s:e + 1])
    except json.JSONDecodeError:
        return None


# ---------- documents -> text (deterministic layer) ----------
def read_docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ElementTree.fromstring(xml)
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    return "\n".join("".join(t.text or "" for t in p.iter(w + "t"))
                     for p in root.iter(w + "p"))


def _pdf_unescape(s):
    return (s.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
             .replace(r"\n", "\n").replace(r"\r", "\r").replace(r"\t", "\t"))


def read_pdf(path):
    """Stdlib PDF text extraction: inflate streams, pull Tj/TJ strings.
    Scanned-image PDFs have no text layer and return empty (no OCR)."""
    raw = Path(path).read_bytes()
    chunks = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
        data = m.group(1).rstrip(b"\r\n")
        try:
            data = zlib.decompress(data)
        except zlib.error:
            pass
        text = data.decode("latin-1", errors="ignore")
        for s in re.findall(r"\((?:\\.|[^()\\])*\)\s*Tj", text):
            chunks.append(_pdf_unescape(s[1:s.rfind(")")]))
        for arr in re.findall(r"\[(.*?)\]\s*TJ", text, re.S):
            parts = re.findall(r"\((?:\\.|[^()\\])*\)", arr)
            chunks.append("".join(_pdf_unescape(p[1:-1]) for p in parts))
    return "\n".join(c for c in chunks if c.strip())


def read_file_text(path):
    suffix = Path(path).suffix.lower()
    if suffix == ".docx":
        return read_docx(path)[:MAX_CHARS]
    if suffix == ".pdf":
        return read_pdf(path)[:MAX_CHARS]
    return Path(path).read_text(encoding="utf-8", errors="ignore")[:MAX_CHARS]


def read_docs(folder):
    docs, skipped = [], []
    for p in sorted(Path(folder).rglob("*")):
        if not p.is_file() or "_butler_output" in p.parts:
            continue
        if p.suffix.lower() not in exts():
            if p.suffix.lower() in PRO_EXTS:
                skipped.append({"file": p.name, "reason": "lite edition: text files only"})
            continue
        try:
            text = read_file_text(p)
        except Exception as exc:
            skipped.append({"file": p.name, "reason": f"unreadable: {exc}"})
            continue
        if text.strip():
            docs.append((p, text))
        else:
            skipped.append({"file": p.name,
                            "reason": "no extractable text (scanned PDF? OCR not supported)"})
    return docs, skipped


# ---------- Context Firewall retrieval (in-memory) ----------
def chunks(text):
    lines, buf, size = text.splitlines(), [], 0
    for ln in lines:
        buf.append(ln); size += len(ln) + 1
        if size >= CHUNK:
            yield "\n".join(buf); buf, size = [], 0
    if buf:
        yield "\n".join(buf)


def terms(text):
    words = re.findall(r"[A-Za-z][A-Za-z0-9_.-]*|\d[\d,.-]*", text)
    cjk = re.findall(r"[\u4e00-\u9fff]+", text)
    grams = [s[i:i + 2] for s in cjk for i in range(len(s) - 1)]
    return set(words) | set(grams)


def retrieve(docs, question, top=6, per_source=2, window=600):
    """Score chunks by question-term hits; return densest windows only."""
    qt = terms(question)
    scored = []
    for p, text in docs:
        for c in chunks(text):
            hits = sum(1 for t in qt if t in c)
            if hits:
                scored.append((hits, str(p), c))
    scored.sort(key=lambda x: -x[0])
    picked, counts = [], {}
    for hits, source, body in scored:
        if counts.get(source, 0) >= per_source:
            continue
        picked.append((source, body))
        counts[source] = counts.get(source, 0) + 1
        if len(picked) >= top:
            break
    out = []
    for source, body in picked:
        best, best_hits = 0, -1
        for m in range(0, max(len(body) - window, 1), 100):
            h = sum(1 for t in qt if t in body[m:m + window])
            if h > best_hits:
                best, best_hits = m, h
        out.append(f"[{Path(source).name}]\n{body[best:best + window]}")
    total = sum(len(t.encode()) for _, t in docs)
    corpus = "\n".join(t for _, t in docs)
    return "\n\n".join(out), total, corpus


# ---------- validation (code verifies, model judges) ----------
DATE_HINTS = ("日期", "到期", "date", "期限", "deadline", "expiry")
AMOUNT_HINTS = ("金額", "總額", "amount", "total", "價", "費用", "fee", "price")
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%Y年%m月%d日")


def _norm(s):
    return re.sub(r"\s+", "", str(s)).lower()


def validate_extract(data, fields, source_text):
    errors = []
    if not isinstance(data, dict):
        return ["output is not a JSON object"]
    evidence = data.get("evidence") or {}
    src = _norm(source_text)
    for f in fields:
        v = data.get(f)
        if v is None or v == "":
            continue
        ev = evidence.get(f)
        if not ev:
            errors.append(f"field '{f}' has no verbatim evidence")
        elif _norm(ev) not in src:
            errors.append(f"field '{f}' evidence not found verbatim in source: {ev!r}")
        if any(h in f.lower() for h in DATE_HINTS):
            ok = False
            for fmt in DATE_FORMATS:
                try:
                    datetime.strptime(str(v).strip(), fmt); ok = True; break
                except ValueError:
                    pass
            if not ok:
                errors.append(f"field '{f}' is not a parseable date: {v!r}")
        if any(h in f.lower() for h in AMOUNT_HINTS):
            if not re.search(r"-?\d[\d,]*\.?\d*", str(v)):
                errors.append(f"field '{f}' is not a parseable amount: {v!r}")
    conf = data.get("confidence")
    if conf is not None and not (isinstance(conf, (int, float)) and 0 <= conf <= 1):
        errors.append(f"confidence must be 0-1: {conf!r}")
    return errors


def extract_with_validation(text, fields, max_attempts=2):
    # Large document: only send windows matching the field names plus
    # amount/date patterns, via the same firewall retrieval.
    if len(text) > 8000:
        context, _, _ = retrieve([(Path("doc"), text)],
                                 " ".join(fields) + " 金額 總額 日期 到期 amount total date",
                                 top=8, per_source=8, window=800)
        send_text = context or text[:8000]
    else:
        send_text = text
    prompt = (
        f"Extract fields {fields} from the document below. Output only a JSON "
        f"object: keys are the field names, null if not found; add confidence "
        f"(0-1); add an evidence object with a verbatim quote from the document "
        f"for every non-null field (copy exactly, do not rewrite). "
        f"If the document contains a voided/superseded value and a revised one, "
        f"use the revised one. No explanation.\n\nDocument:\n{send_text}")
    data, errors = None, ["not attempted"]
    for _ in range(max_attempts):
        data = parse_json(ask_model(prompt))
        errors = validate_extract(data, fields, text) if data else ["output is not valid JSON"]
        if not errors:
            break
        prompt += ("\n\nYour previous output failed code validation. Fix these "
                   "errors and output the complete JSON again:\n"
                   + "\n".join(f"- {e}" for e in errors))
    return data or {}, errors


# ---------- commands ----------
def cmd_check(args):
    result = {"python": sys.version.split()[0], "edition": EDITION,
              "ollama": OLLAMA, "model": MODEL, "ollama_reachable": False,
              "model_present": False}
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=10) as r:
            tags = json.loads(r.read())
        result["ollama_reachable"] = True
        names = [m.get("name", "") for m in tags.get("models", [])]
        result["models"] = names
        result["model_present"] = any(n == MODEL or n.startswith(MODEL + ":")
                                      for n in names)
    except Exception as exc:
        result["error"] = str(exc)
        result["hint"] = "Start Ollama, then: ollama pull " + MODEL
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ollama_reachable"] else 1


def cmd_ask(args):
    docs, skipped = read_docs(args.folder)
    if not docs:
        print(json.dumps({"answer": None, "note": "no readable documents",
                          "skipped": skipped}, ensure_ascii=False))
        return 1
    context, total, corpus = retrieve(docs, args.question)
    if not context:
        print(json.dumps({"answer": None, "evidence": "",
                          "note": "no matching passage in documents",
                          "skipped": skipped}, ensure_ascii=False))
        return 0
    prompt = ("Answer only from the material below; do not use outside "
              "knowledge. If the material has no answer, answer null. "
              "Reply with one JSON object only, example: "
              "{\"answer\": \"...\", \"evidence\": [\"one verbatim sentence "
              "copied from the material\"]}. If the question asks several "
              "things, answer all of them, with one evidence quote per fact. "
              "Each evidence quote must be copied verbatim, "
              "character for character. Answer in the language of the question."
              f"\n\nMaterial:\n{context}\n\nQuestion: {args.question}")
    t0 = time.time()
    reply = ask_model(prompt)
    def evidence_list(data):
        ev = data.get("evidence", [])
        if isinstance(ev, str):
            # Split a concatenated multi-quote block into its lines so each
            # line can be verified on its own.
            return [ln.strip() for ln in ev.splitlines() if ln.strip()]
        return [str(e).strip() for e in ev if str(e).strip()]

    def all_verbatim(evs):
        return bool(evs) and all(
            _norm(e.strip("「」\"")) in _norm(corpus) for e in evs)

    data = parse_json(reply) or {}
    ans, ev = str(data.get("answer", "")), evidence_list(data)
    retries = 0
    if ans and ans != "null" and not all_verbatim(ev):
        retries = 1
        retry = (prompt + f"\n\nYour evidence {ev} does not exist verbatim "
                 "in the material. Answer the same question again; evidence "
                 "must be a list of short sentences copied exactly, one per "
                 "fact. JSON only.")
        data2 = parse_json(ask_model(retry)) or {}
        ev2 = evidence_list(data2)
        if all_verbatim(ev2):
            ans, ev = str(data2.get("answer", "")), ev2
    sent = len(prompt.encode())
    print(json.dumps({
        "answer": ans, "evidence": ev,
        "evidence_verbatim": all_verbatim(ev),
        "needs_review": bool(ans) and ans != "null" and not all_verbatim(ev),
        "retries": retries, "secs": round(time.time() - t0, 1),
        "sent_bytes": sent, "total_bytes": total,
        "saved_pct": round(100 * (1 - sent / total), 1) if total else None,
        "skipped": skipped,
    }, ensure_ascii=False))
    return 0


def _require_pro(cmd):
    if EDITION == "lite":
        print(json.dumps({"error": f"'{cmd}' is a Pro feature; Lite covers "
                                   "text-file Q&A with verbatim evidence."},
                         ensure_ascii=False))
        return False
    return True


TEMPLATES = {
    "invoice": ["date", "company", "total_amount", "due_date"],
    "invoice-zh": ["日期", "公司", "總金額", "到期日"],
    "contract": ["parties", "contract_amount", "expiry_date"],
    "contract-zh": ["甲方", "合約金額", "到期日"],
    "receipt": ["date", "company", "total_amount"],
    "receipt-zh": ["日期", "公司", "總金額"],
}


def cmd_extract(args):
    if not _require_pro("extract"):
        return 1
    if args.template:
        if args.template not in TEMPLATES:
            print(json.dumps({"error": f"unknown template {args.template!r}",
                              "templates": sorted(TEMPLATES)},
                             ensure_ascii=False))
            return 1
        fields = TEMPLATES[args.template]
    elif args.fields:
        fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    else:
        print(json.dumps({"error": "give --fields or --template",
                          "templates": sorted(TEMPLATES)}, ensure_ascii=False))
        return 1
    docs, skipped = read_docs(args.folder)
    rows = []
    for p, text in docs:
        data, errors = extract_with_validation(text, fields)
        row = {"file": p.name, **{f: data.get(f) for f in fields},
               "confidence": data.get("confidence"),
               "evidence": data.get("evidence") or {},
               "needs_review": bool(errors), "validation_errors": errors}
        rows.append(row)
        print(json.dumps({k: row[k] for k in ["file"] + fields +
                          ["confidence", "needs_review"]}, ensure_ascii=False))
    out = Path(args.out) if args.out else Path(args.folder) / "_butler_output"
    out.mkdir(parents=True, exist_ok=True)
    (out / "extract.json").write_text(
        json.dumps({"rows": rows, "skipped": skipped}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    with open(out / "extract.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["file"] + fields +
                           ["confidence", "needs_review", "validation_errors"],
                           extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "validation_errors": "; ".join(r["validation_errors"])})
    flagged = sum(r["needs_review"] for r in rows)
    print(f"Done: {len(rows)} documents, {flagged} need review, "
          f"{len(skipped)} skipped. Results in {out}")
    return 0


def cmd_classify(args):
    if not _require_pro("classify"):
        return 1
    labels = [l.strip() for l in args.labels.split(",") if l.strip()]
    docs, skipped = read_docs(args.folder)
    rows = []
    for p, text in docs:
        context, _, _ = retrieve([(p, text)], " ".join(labels),
                                 top=4, per_source=4, window=800)
        prompt = (f"Classify the document as exactly one of: {labels}. "
                  f"Output JSON only: {{\"label\": \"...\", \"reason\": \"one line\"}}."
                  f"\n\nDocument:\n{context or text[:6000]}")
        data = parse_json(ask_model(prompt)) or {}
        if data.get("label") not in labels:
            data = parse_json(ask_model(
                prompt + f"\n\nlabel must be one of {labels}; you gave "
                         f"{data.get('label')!r}. Output again.")) or {}
        if data.get("label") not in labels:
            data = {"label": labels[-1], "reason": "validation failed; needs human",
                    "needs_review": True}
        rows.append({"file": p.name, **data})
        print(json.dumps(rows[-1], ensure_ascii=False))
    out = Path(args.out) if args.out else Path(args.folder) / "_butler_output"
    out.mkdir(parents=True, exist_ok=True)
    (out / "classify.json").write_text(
        json.dumps({"rows": rows, "skipped": skipped}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"Done: {len(rows)} documents listed (nothing moved). Results in {out}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Local Doc Butler (private, local model)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    a = sub.add_parser("ask"); a.add_argument("folder"); a.add_argument("question")
    a.set_defaults(fn=cmd_ask)
    e = sub.add_parser("extract"); e.add_argument("folder")
    e.add_argument("--fields"); e.add_argument("--template",
                   choices=sorted(TEMPLATES)); e.add_argument("--out")
    e.set_defaults(fn=cmd_extract)
    c = sub.add_parser("classify"); c.add_argument("folder")
    c.add_argument("--labels", required=True); c.add_argument("--out")
    c.set_defaults(fn=cmd_classify)
    args = ap.parse_args()
    sys.exit(args.fn(args) or 0)


if __name__ == "__main__":
    main()
