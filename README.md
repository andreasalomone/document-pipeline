# 📄 Document Processing Pipeline

> **A production-ready, drop-in solution for extracting content from documents (PDF, DOCX, XLSX, EML, Images) and preparing them for Large Language Model (LLM) consumption.**

---

## Executive Summary

This repository provides a **battle-tested document processing pipeline** extracted from a production insurance claims management system. It solves a common problem: taking raw user-uploaded files and converting them into a standardized format that can be fed into Multimodal LLMs like **Google Gemini** or **OpenAI GPT-4o**.

### What It Does

| Input | Output |
|-------|--------|
| PDF, JPG, PNG, WEBP, GIF | `VisionEntry`: Path + MIME type (ready for Vision API) |
| DOCX | `TextEntry`: Extracted text content |
| XLSX | `TextEntry`: Markdown-formatted tables |
| EML | `TextEntry` for body + recursively processes attachments |
| TXT | `TextEntry`: Raw text with encoding detection |

### Key Features

- ✅ **Security-First**: Filename sanitization, path traversal protection, size limits
- ✅ **Memory-Safe**: Streaming XML parsing, shared strings caps for XLSX
- ✅ **Email Intelligence**: Strips quoted text and signatures using Talon ML
- ✅ **Recursion Protection**: Max depth limits for nested EML attachments
- ✅ **Type-Safe**: Full TypedDict definitions for IDE autocompletion
- ✅ **Frontend Included**: Drag-and-drop React component with real progress tracking

> **🚀 New to this module?** Check out the [**INTEGRATION_GUIDE.md**](./INTEGRATION_GUIDE.md) for step-by-step instructions on how to drop this into your existing application.

---

## Repository Structure

```
.
├── backend/
│   ├── processor/
│   │   ├── __init__.py
│   │   ├── document_processor.py   # Main API: process_uploaded_file()
│   │   ├── email_utils.py          # Talon-based email cleaning
│   │   └── sanitizer.py            # Security constants & functions
│   └── requirements.txt            # Python dependencies
│
├── frontend/
│   ├── DocumentUploader.tsx        # React drag-and-drop component
│   └── package.json                # Peer dependencies
│
├── .gitignore
├── README.md                       # This file
├── INTEGRATION_GUIDE.md            # Step-by-step integration instructions
└── ruthless-audit.md               # Code quality audit results
```

---

## Quick Start

### Backend (Python)

```bash
cd backend
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

```python
from processor.document_processor import process_uploaded_file

# Process any supported file
results = process_uploaded_file(
    filepath="/path/to/document.pdf",
    upload_folder="/tmp/uploads"  # For EML attachment extraction
)

for entry in results:
    if entry["type"] == "vision":
        print(f"📄 Vision file: {entry['filename']} ({entry['mime_type']})")
        print(f"   Local path: {entry['path']}")
    elif entry["type"] == "text":
        print(f"📝 Text content from: {entry['filename']}")
        print(f"   Preview: {entry['content'][:200]}...")
    elif entry["type"] == "error":
        print(f"❌ Error: {entry['message']}")
```

### Frontend (React/TypeScript)

```bash
cd frontend
npm install react framer-motion lucide-react clsx tailwind-merge
```

```tsx
import { DocumentUploader } from './DocumentUploader';

function MyApp() {
  return (
    <DocumentUploader
      initiateUploadUrl="/api/documents/initiate"
      confirmUploadUrl={(docId) => `/api/documents/${docId}/confirm`}
      getHeaders={async () => ({ Authorization: `Bearer ${token}` })}
      onUploadComplete={() => refetchDocuments()}
    />
  );
}
```

---

## API Reference

### `process_uploaded_file(filepath, upload_folder, depth=0)`

Main entry point for processing documents.

**Parameters:**
- `filepath` (str): Absolute path to the file to process
- `upload_folder` (str): Directory for extracting EML attachments
- `depth` (int): Internal recursion counter (leave at default)

**Returns:** `List[ProcessedEntry]`

Each entry is one of:

#### `VisionEntry`
```python
{
    "type": "vision",
    "path": "/absolute/path/to/file.pdf",
    "mime_type": "application/pdf",
    "filename": "invoice.pdf",
    "content_hash": "a1b2c3..."  # MD5 for deduplication
}
```

#### `TextEntry`
```python
{
    "type": "text",
    "content": "Extracted text content...",
    "filename": "report.docx",
    "content_hash": "d4e5f6..."
}
```

#### `ErrorEntry`
```python
{
    "type": "error",  # or "warning", "unsupported"
    "filename": "corrupted.xlsx",
    "message": "File is not a valid zip/xlsx archive"
}
```

---

## Supported File Types

| Extension | Handler | Output Type | Notes |
|-----------|---------|-------------|-------|
| `.pdf` | `prepare_pdf_for_llm` | Vision | Sent directly to Vision API |
| `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif` | `prepare_image_for_llm` | Vision | Validated with PIL |
| `.docx` | `extract_text_from_docx` | Text | Streaming XML parsing |
| `.xlsx` | `extract_text_from_xlsx` | Text | Markdown table output |
| `.txt` | `extract_text_from_txt` | Text | Auto-detects encoding |
| `.eml` | `process_eml_file` | Mixed | Recursive attachment processing |

---

## Security & Safety

### Built-in Protections

| Protection | Implementation |
|------------|----------------|
| Path Traversal | `sanitize_filename()` strips `../` and special chars |
| Memory DoS | XLSX capped at 50K shared strings, 10K rows |
| Attachment Bomb | EML recursion depth limited to 3 |
| Large Files | Attachments > 25MB rejected |
| Tiny Images | Signature icons (< 5KB, < 100px) auto-skipped |

### Configurable Limits (in `sanitizer.py`)

```python
MAX_RECURSION_DEPTH = 3
MAX_EML_ATTACHMENTS = 20
MAX_ATTACHMENT_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB
TINY_IMAGE_THRESHOLD_BYTES = 5 * 1024         # 5 KB
```

---

## Integration Patterns

### With FastAPI (Async)

The processor uses synchronous I/O. Wrap it in a threadpool:

```python
from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool

@app.post("/process")
async def process_document(file: UploadFile):
    # Save to temp file first
    temp_path = f"/tmp/{file.filename}"
    with open(temp_path, "wb") as f:
        f.write(await file.read())

    # Run blocking processor in threadpool
    results = await run_in_threadpool(
        process_uploaded_file,
        temp_path,
        "/tmp/uploads"
    )
    return results
```

### With Multimodal LLMs (Gemini, GPT-4o)

The `path` field contains **local paths**. You must upload to cloud storage first:

```python
from google.cloud import storage

def prepare_for_gemini(entries):
    client = storage.Client()
    bucket = client.bucket("my-bucket")

    for entry in entries:
        if entry["type"] == "vision":
            blob = bucket.blob(f"docs/{entry['filename']}")
            blob.upload_from_filename(entry["path"])
            entry["gcs_uri"] = f"gs://my-bucket/docs/{entry['filename']}"

    return entries
```

---

## Dependencies

### Backend (Python 3.10+)

| Package | Purpose |
|---------|---------|
| `pymupdf` | PDF handling (not used for extraction, just validation) |
| `Pillow` | Image validation and dimension checking |
| `mail-parser` | EML parsing |
| `charset-normalizer` | Text file encoding detection |
| `talon` | Email signature and quote stripping (ML-based) |

### Frontend (React 18+)

| Package | Purpose |
|---------|---------|
| `framer-motion` | Drag physics and animations |
| `lucide-react` | Icons |
| `clsx` + `tailwind-merge` | Class name utilities |

---

## License

MIT — Use freely in your projects.

---

## Contributing

1. Fork the repository
2. Create a feature branch
3. Run the audit: See `ruthless-audit.md` for quality standards
4. Submit a PR
