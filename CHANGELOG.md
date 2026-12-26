# Changelog

## 0.1.0 — 2026-12-24 (prototype, verified on Jarvis / qwen3:8b)
- Integrated pipeline: txt/md/csv/json/pdf/docx -> Context Firewall
  retrieval -> local model -> verbatim evidence verification.
- Commands: check, ask, extract (fields or templates), classify.
- Lite/Pro editions; in-memory index only; zero dependencies.
- Verified: 12/12 deterministic tests; on-device extraction 4/4 trap
  documents correct, needs_review 0; Q&A evidence verbatim after fix.
