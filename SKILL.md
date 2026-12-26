---
name: local-doc-butler
description: Private local document Q&A and field extraction for small local models. Ask a folder of documents (txt/md/csv/json, Pro adds pdf/docx) and get answers with verbatim, code-verified evidence; extract invoice/contract fields to CSV/JSON with needs_review flagging. Runs fully offline via Ollama; documents never leave the machine.
---

# Local Doc Butler

Use when the user wants to ask questions about their own documents, or
extract structured fields (dates, amounts, parties) from invoices and
contracts, without sending anything to the cloud.

## Commands

- Check setup first: `python3 scripts/doc_butler.py check`
- Ask: `python3 scripts/doc_butler.py ask <folder> "<question>"`
  Returns JSON: answer, evidence, evidence_verbatim, needs_review,
  sent_bytes, total_bytes, saved_pct.
- Extract (Pro): `python3 scripts/doc_butler.py extract <folder> --fields date,amount,company`
  Writes `_butler_output/extract.json` and `extract.csv`.
- Classify (Pro): `python3 scripts/doc_butler.py classify <folder> --labels invoice,contract,other`
  Lists labels only; never moves files.

## Rules

- If `evidence_verbatim` is false or `needs_review` is true, say so
  plainly; never present an unverified answer as fact.
- If the answer is null, the documents do not contain it; do not guess.
- Report skipped files and why (e.g. scanned PDF without a text layer).
- Originals are never modified; results go to `_butler_output/`.
