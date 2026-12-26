# Local Doc Butler

Private document Q&A and field extraction that runs entirely on your own
machine with a small local model (e.g. Mac mini + Ollama `qwen3:8b`).
Your documents never leave your computer. Zero dependencies — Python
standard library only.

**Code does correctness, the model only judges.** Every answer must carry
a verbatim quote from your documents, verified by code. Anything that
cannot be verified is flagged `needs_review` instead of pretending to be
correct. A Context Firewall retrieval layer sends only the matching
passages to the model, so an 8B model stays fast and accurate on a folder
of documents instead of drowning in the full text.

## Quick start

1. Install [Ollama](https://ollama.com) and pull a model:
   `ollama pull qwen3:8b`
2. Check your setup: `python3 scripts/doc_butler.py check`
3. Ask a folder: `python3 scripts/doc_butler.py ask ./docs "Which contract expires first?"`
4. Extract fields (Pro): `python3 scripts/doc_butler.py extract ./docs --fields date,amount,company`

Results are written to `_butler_output/` (JSON + CSV). Originals are never
modified. The index lives in memory only — no persistent copy of your
documents is created.

## Editions

- **Lite (free):** Q&A over txt/md/csv/json with verbatim evidence and
  `needs_review` flagging.
- **Pro:** adds PDF/DOCX pipeline, batch field extraction with CSV/JSON
  export, document classification, invoice/contract field templates,
  updates and email support.

## Known limits

- Scanned-image PDFs have no text layer; OCR is not supported yet.
- Some Chinese PDFs with CID-encoded fonts extract incompletely.
- Retrieval is term-based (CJK bigrams + words), not semantic search.
- Verified with `qwen3:8b` on Mac-mini-class hardware; other models are
  not yet verified.

---

# 本地文件管家

私隱優先的本地文件問答與欄位抽取，全部喺你自己部機用小本地模型
（例如 Mac mini + Ollama `qwen3:8b`）運行，文件永不離開你部電腦。
零依賴，只用 Python 標準庫。

**程式做正確、模型做判斷。**每個答案必須附逐字原文證據，由程式驗證；
驗證唔到就標記 `needs_review`，唔假裝正確。Context Firewall 檢索層
只傳命中片段俾模型，8B 模型面對成個資料夾都保持快同準。

## 快速開始

1. 安裝 Ollama，下載模型：`ollama pull qwen3:8b`
2. 檢查設定：`python3 scripts/doc_butler.py check`
3. 問資料夾：`python3 scripts/doc_butler.py ask ./docs "邊份合約最快到期？"`
4. 抽欄位（Pro）：`python3 scripts/doc_butler.py extract ./docs --fields 日期,金額,公司`

結果寫入 `_butler_output/`（JSON + CSV），唔改原文件。索引只存在
記憶體，唔會留低文件副本。

## 版本

- **Lite（免費）**：txt/md/csv/json 問答，附逐字證據同 `needs_review`。
- **Pro**：PDF/DOCX 完整管線、批次抽欄位匯出、文件分類、
  發票／合約範本、更新同電郵支援。

## 已知限制

- 掃描圖片型 PDF 無文字層，暫不支援 OCR。
- 部分中文 PDF（CID 編碼）抽字不完整。
- 檢索靠詞彙計分（中文雙字詞），唔係語意搜尋。
- 只驗證過 `qwen3:8b`／Mac mini 級裝置，其他模型未驗證。
