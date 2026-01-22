# 📘 Integration Guide: Document Processing Pipeline

> **Complete step-by-step instructions for integrating this document processing module into your existing application.**

---

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Backend Integration (Python)](#backend-integration-python)
3. [Frontend Integration (React/TypeScript)](#frontend-integration-reacttypescript)
4. [API Endpoint Implementation](#api-endpoint-implementation)
5. [Common Integration Patterns](#common-integration-patterns)
6. [Troubleshooting](#troubleshooting)

---

## Prerequisites

### Backend Requirements
- Python 3.10 or higher
- Virtual environment manager (`venv` or `virtualenv`)
- An async web framework (FastAPI, Flask, Django, etc.)
- File storage solution (local disk, S3, GCS, etc.)

### Frontend Requirements
- React 18+
- Tailwind CSS (required for styling)
- Package manager (npm, yarn, pnpm, or bun)

---

## Backend Integration (Python)

### Step 1: Copy the Processor Module

Copy the entire `backend/processor/` directory into your project:

```bash
# From this repo's root
cp -r backend/processor /path/to/your/project/app/
```

Your project structure should now look like:
```
your-project/
├── app/
│   ├── processor/          # ← The copied module
│   │   ├── __init__.py
│   │   ├── document_processor.py
│   │   ├── email_utils.py
│   │   └── sanitizer.py
│   ├── routes/
│   └── main.py
```

### Step 2: Install Dependencies

Add these packages to your `requirements.txt`:

```txt
pymupdf>=1.23.0
Pillow>=10.0.0
mail-parser>=3.15.0
charset-normalizer>=3.0.0
talon>=1.0.0
```

Then install:
```bash
pip install -r requirements.txt
```

> **Note**: `talon` is used for email signature stripping and may take ~500ms to initialize on first use. It's optional but recommended.

### Step 3: Import and Use

```python
from app.processor.document_processor import process_uploaded_file

# Process any supported file
results = process_uploaded_file(
    filepath="/tmp/uploads/invoice.pdf",
    upload_folder="/tmp/uploads"  # For EML attachment extraction
)

# Handle results
for entry in results:
    if entry["type"] == "vision":
        # PDF or image file - ready for Vision API
        print(f"Vision file: {entry['path']}")
        print(f"MIME type: {entry['mime_type']}")

    elif entry["type"] == "text":
        # Extracted text content
        print(f"Text from: {entry['filename']}")
        print(f"Content: {entry['content'][:200]}...")

    elif entry["type"] == "error":
        # Processing error
        print(f"Error: {entry['message']}")
```

---

## Frontend Integration (React/TypeScript)

### Step 1: Copy the Component

Copy the `DocumentUploader.tsx` file into your components directory:

```bash
cp frontend/DocumentUploader.tsx /path/to/your/project/src/components/
```

### Step 2: Install Dependencies

```bash
npm install framer-motion lucide-react clsx tailwind-merge
# or
bun add framer-motion lucide-react clsx tailwind-merge
```

### Step 3: Ensure Tailwind CSS is Configured

The component **requires Tailwind CSS**. Verify your `tailwind.config.js` includes:

```javascript
/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./src/**/*.{js,ts,jsx,tsx}",
    // Make sure this matches where you put DocumentUploader.tsx
  ],
  theme: {
    extend: {},
  },
  plugins: [],
}
```

### Step 4: Use the Component

```tsx
import { DocumentUploader } from '@/components/DocumentUploader';

function MyPage() {
  return (
    <DocumentUploader
      initiateUploadUrl="/api/documents/initiate"
      confirmUploadUrl={(docId) => `/api/documents/${docId}/confirm`}
      getHeaders={async () => ({
        Authorization: `Bearer ${yourAuthToken}`
      })}
      onUploadComplete={() => {
        console.log('Upload complete!');
        // Refresh your document list, etc.
      }}
    />
  );
}
```

---

## API Endpoint Implementation

The frontend component expects a **3-step upload flow**:

1. **Initiate**: Get a signed upload URL
2. **Upload**: Frontend uploads directly to storage
3. **Confirm**: Trigger backend processing

### Example: FastAPI Implementation

```python
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
import uuid
from typing import Dict, Any

from app.processor.document_processor import process_uploaded_file

app = FastAPI()

# In-memory storage for demo (use Redis/DB in production)
pending_uploads: Dict[str, Dict[str, Any]] = {}

class InitiateUploadRequest(BaseModel):
    filename: str
    content_type: str

@app.post("/api/documents/initiate")
async def initiate_upload(req: InitiateUploadRequest):
    """
    Step 1: Generate a unique document ID and signed upload URL.
    """
    document_id = str(uuid.uuid4())

    # For local storage (production: generate S3/GCS signed URL)
    upload_path = f"/tmp/uploads/{document_id}_{req.filename}"

    pending_uploads[document_id] = {
        "filename": req.filename,
        "path": upload_path,
        "status": "pending"
    }

    # Return a local endpoint for upload (in production: S3 presigned URL)
    return {
        "document_id": document_id,
        "upload_url": f"/api/documents/{document_id}/upload"
    }

@app.put("/api/documents/{document_id}/upload")
async def upload_file(document_id: str, file: UploadFile):
    """
    Step 2: Receive the file from frontend.
    (In production with S3/GCS, frontend uploads directly - this endpoint not needed)
    """
    if document_id not in pending_uploads:
        raise HTTPException(status_code=404, detail="Document not found")

    upload_path = pending_uploads[document_id]["path"]

    # Save file
    with open(upload_path, "wb") as f:
        content = await file.read()
        f.write(content)

    return {"status": "uploaded"}

@app.post("/api/documents/{document_id}/confirm")
async def confirm_upload(document_id: str):
    """
    Step 3: Process the uploaded document.
    """
    if document_id not in pending_uploads:
        raise HTTPException(status_code=404, detail="Document not found")

    doc_info = pending_uploads[document_id]
    filepath = doc_info["path"]

    # Process in threadpool (processor uses blocking I/O)
    results = await run_in_threadpool(
        process_uploaded_file,
        filepath,
        "/tmp/uploads"
    )

    # Store results in your database
    # await db.documents.insert({
    #     "id": document_id,
    #     "filename": doc_info["filename"],
    #     "processed_data": results,
    #     "status": "processed"
    # })

    pending_uploads[document_id]["status"] = "processed"
    pending_uploads[document_id]["results"] = results

    return {
        "status": "success",
        "document_id": document_id,
        "results": results
    }
```

### Example: With Cloud Storage (S3/Supabase)

If you're using cloud storage, the flow is slightly different:

```python
@app.post("/api/documents/initiate")
async def initiate_upload(req: InitiateUploadRequest):
    document_id = str(uuid.uuid4())

    # Generate presigned URL for S3/Supabase Storage
    storage_path = f"documents/{document_id}/{req.filename}"
    signed_url = await generate_presigned_upload_url(
        bucket="my-bucket",
        path=storage_path,
        content_type=req.content_type
    )

    await db.documents.insert({
        "id": document_id,
        "filename": req.filename,
        "storage_path": storage_path,
        "status": "uploading"
    })

    return {
        "document_id": document_id,
        "upload_url": signed_url  # Frontend uploads directly to S3
    }

@app.post("/api/documents/{document_id}/confirm")
async def confirm_upload(document_id: str):
    """Download from storage, process, then re-upload results."""
    doc = await db.documents.get(document_id)

    # Download file from storage to temp location
    temp_path = f"/tmp/{document_id}_{doc['filename']}"
    await download_from_storage(doc["storage_path"], temp_path)

    # Process
    results = await run_in_threadpool(
        process_uploaded_file,
        temp_path,
        "/tmp/uploads"
    )

    # Store results
    await db.documents.update(document_id, {
        "status": "processed",
        "processed_data": results
    })

    # Clean up temp file
    os.remove(temp_path)

    return {"status": "success", "document_id": document_id}
```

---

## Common Integration Patterns

### Pattern 1: Feeding Results to LLM (Gemini, GPT-4o)

```python
from google.generativeai import GenerativeModel

async def analyze_document_with_llm(document_id: str):
    # Get processed results
    doc = await db.documents.get(document_id)
    results = doc["processed_data"]

    # Prepare content for LLM
    parts = []

    for entry in results:
        if entry["type"] == "text":
            parts.append(entry["content"])

        elif entry["type"] == "vision":
            # Upload to cloud storage if not already there
            gcs_uri = await upload_to_gcs(entry["path"])
            parts.append({
                "mime_type": entry["mime_type"],
                "file_uri": gcs_uri
            })

    # Send to Gemini
    model = GenerativeModel("gemini-2.0-flash-exp")
    response = model.generate_content([
        "Extract all invoice details from these documents:",
        *parts
    ])

    return response.text
```

### Pattern 2: Deduplication Using Content Hash

```python
async def upload_with_dedup(document_id: str):
    results = await process_document(document_id)

    for entry in results:
        if entry.get("content_hash"):
            # Check if we've seen this exact file before
            existing = await db.documents.find_one({
                "content_hash": entry["content_hash"]
            })

            if existing:
                print(f"Duplicate file detected: {entry['filename']}")
                # Skip processing or link to existing record
                return existing

    # New file, proceed with storage
    await store_results(results)
```

### Pattern 3: Email Thread Reconstruction

```python
def reconstruct_email_thread(eml_results):
    """Process results from .eml file with attachments."""
    email_body = None
    attachments = []

    for entry in eml_results:
        if entry.get("original_filetype") == "eml":
            # This is the email body
            email_body = {
                "content": entry["content"],
                "metadata": entry.get("email_metadata", {})
            }
        else:
            # Attachment content
            attachments.append(entry)

    return {
        "email": email_body,
        "attachments": attachments
    }
```

---

## Configuration

### Backend: Adjusting Limits

Edit `processor/sanitizer.py` to customize security limits:

```python
# Maximum nested EML depth (prevents infinite recursion)
MAX_RECURSION_DEPTH = 3

# Maximum attachments per email (prevents ZIP bombs)
MAX_EML_ATTACHMENTS = 20

# Maximum attachment size (25 MB default)
MAX_ATTACHMENT_SIZE_BYTES = 25 * 1024 * 1024

# Skip tiny images (likely signatures/icons)
TINY_IMAGE_THRESHOLD_BYTES = 5 * 1024
TINY_IMAGE_DIMENSION_PX = 100
```

### Frontend: Customization Options

#### Using a Custom Trigger

```tsx
<DocumentUploader
  initiateUploadUrl="/api/documents/initiate"
  confirmUploadUrl={(id) => `/api/documents/${id}/confirm`}
  trigger={
    <button className="btn-primary">
      📎 Attach Documents
    </button>
  }
/>
```

#### Styling the Dropzone

The component uses Tailwind classes. To customize, edit `DocumentUploader.tsx`:

```tsx
// Change the dropzone colors
className={cn(
  "relative group cursor-pointer overflow-hidden rounded-2xl border-2 border-dashed p-8",
  dragActive
    ? "border-purple-500 bg-purple-50/50"  // ← Custom active color
    : "border-gray-200 hover:border-purple-400"
)}
```

---

## Troubleshooting

### Backend Issues

#### **Error: "ModuleNotFoundError: No module named 'processor'"**

**Solution**: Ensure you copied the `processor/` directory correctly and it contains `__init__.py`.

```bash
ls -la app/processor/
# Should show: __init__.py, document_processor.py, email_utils.py, sanitizer.py
```

#### **Error: "Talon not installed"**

**Solution**: This is a warning, not an error. Email signature stripping will be skipped. To fix:

```bash
pip install talon
```

#### **Processor is slow in async endpoints**

**Solution**: Wrap the processor in a threadpool:

```python
from fastapi.concurrency import run_in_threadpool

results = await run_in_threadpool(
    process_uploaded_file,
    filepath,
    upload_folder
)
```

#### **MemoryError when processing large XLSX files**

**Solution**: The processor caps shared strings at 50,000 and rows at 10,000. If you need larger files, edit `document_processor.py`:

```python
MAX_SHARED_STRINGS_COUNT = 100_000  # Increase limit
MAX_XLSX_SHEET_ROWS = 50_000
```

### Frontend Issues

#### **Component looks unstyled**

**Solution**: You forgot to install/configure Tailwind CSS. Follow [Tailwind Installation Guide](https://tailwindcss.com/docs/installation).

#### **Upload stuck at 0%**

**Solution**: Check your API endpoints are CORS-enabled and returning the correct response format:

```python
# FastAPI CORS
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],  # Your frontend URL
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

#### **"Failed to initiate upload" error**

**Solution**: Check the response from `/api/documents/initiate`. It must return:

```json
{
  "document_id": "uuid-here",
  "upload_url": "https://..."
}
```

---

## Next Steps

### Recommended Enhancements

1. **Add Authentication**: Ensure `getHeaders()` includes your auth token
2. **Progress Persistence**: Store upload status in a database for resume capability
3. **Virus Scanning**: Integrate ClamAV or similar before processing
4. **File Type Validation**: Server-side validation in addition to MIME type checking
5. **Rate Limiting**: Prevent abuse of upload endpoints

### Production Checklist

- [ ] Configure proper file size limits
- [ ] Set up cloud storage (S3, GCS, Supabase Storage)
- [ ] Implement authentication/authorization
- [ ] Add database persistence for processed results
- [ ] Set up monitoring and logging
- [ ] Configure CORS properly
- [ ] Add virus scanning
- [ ] Test with large files (edge cases)
- [ ] Document your specific API contract

---

## Support

For issues specific to this integration guide:
- Check the [README.md](./README.md) for module documentation
- Review the [ruthless-audit.md](./ruthless-audit.md) for known limitations
- File an issue in the repository

For framework-specific issues (FastAPI, Next.js, etc.), refer to their official documentation.

---

**Happy Integrating! 🚀**
