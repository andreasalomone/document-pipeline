import base64
import binascii
import datetime
import functools
import hashlib
import io
import logging
import mimetypes
import os
import re
import string
import uuid
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Callable, Dict, List, TypeVar, TypedDict, Literal, Union, Optional

import fitz  # PyMuPDF
import mailparser
from charset_normalizer import from_bytes
from PIL import Image

from .sanitizer import (
    sanitize_filename,
    sanitize_text_content,
    strip_html,
    MAX_RECURSION_DEPTH,
    MAX_EML_ATTACHMENTS,
    MAX_ATTACHMENT_SIZE_BYTES,
    MAX_B64_STRING_LENGTH,
    TINY_IMAGE_THRESHOLD_BYTES,
    TINY_IMAGE_DIMENSION_PX,
    IMAGE_EXTENSIONS_FOR_LLM,
    TINY_IMAGE_EXTENSIONS,
    EXCLUDED_EXTENSIONS,
    EXT_JPG,
    EXT_JPEG,
    EXT_PNG,
    EXT_WEBP,
    EXT_GIF,
)
from .email_utils import clean_email_body

logger = logging.getLogger(__name__)


# --- TypedDict Definitions for Type Safety ---
class VisionEntry(TypedDict):
    """Represents a file to be processed via Vision API (PDF, Images)."""
    type: Literal["vision"]
    path: str
    mime_type: str
    filename: str
    content_hash: Optional[str]


class TextEntry(TypedDict):
    """Represents extracted text content (DOCX, XLSX, TXT, EML body)."""
    type: Literal["text"]
    content: str
    filename: str
    content_hash: Optional[str]


class ErrorEntry(TypedDict):
    """Represents an error during processing."""
    type: Literal["error", "warning", "unsupported"]
    filename: str
    message: str


# Union type for all possible return entries
ProcessedEntry = Union[VisionEntry, TextEntry, ErrorEntry, Dict[str, Any]]


# --- XLSX Constants ---
MAX_SHARED_STRINGS_COUNT = 50_000
MAX_XLSX_SHEET_ROWS = 10_000
MAX_XLSX_TEXT_OUTPUT = 5 * 1024 * 1024  # 5 MB
MAX_COL_WIDTH = 50
EXCEL_EPOCH = datetime.datetime(1899, 12, 30)

F = TypeVar("F", bound=Callable[..., Any])



def handle_extraction_errors() -> Callable[[F], F]:
    """Decorator to handle common exceptions during file processing."""

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(file_path: str, *args: Any, **kwargs: Any) -> Any:
            try:
                return func(file_path, *args, **kwargs)
            except (
                ValueError,
                fitz.FileDataError,
                zipfile.BadZipFile,
            ) as e:
                logger.warning(f"Domain error processing {file_path}: {e}")
                return [
                    {
                        "type": "error",
                        "filename": os.path.basename(file_path),
                        "message": str(e),
                    }
                ]
            except MemoryError as e:
                logger.critical(f"CRITICAL: Out of memory processing {file_path}: {e}")
                raise
            except OSError as e:
                # ENOSPC (28) = No space left on device, EDQUOT (122) = Disk quota exceeded
                if hasattr(e, "errno") and e.errno in [28, 122]:
                    logger.critical(f"CRITICAL: Disk full processing {file_path}: {e}")
                    raise
                logger.error(f"OS error processing {file_path}: {e}", exc_info=True)
                raise
            except Exception as e:
                logger.error(
                    f"Critical failure processing {file_path}: {e}", exc_info=True
                )
                raise

        return wrapper  # type: ignore

    return decorator


@handle_extraction_errors()
def prepare_pdf_for_llm(pdf_path: str) -> List[Dict[str, Any]]:
    """
    Prepares a PDF for LLM processing (Vision API).
    """
    return [
        {
            "type": "vision",
            "path": pdf_path,
            "mime_type": "application/pdf",
            "filename": sanitize_filename(os.path.basename(pdf_path)),
        }
    ]


@handle_extraction_errors()
def prepare_image_for_llm(image_path: str) -> List[Dict[str, Any]]:
    pil_format = None
    with Image.open(image_path) as img:
        img.verify()
        pil_format = img.format

    mime_type, _ = mimetypes.guess_type(image_path)

    if (not mime_type or not mime_type.startswith("image/")) and pil_format:
        fmt = pil_format.upper()
        if fmt == "JPEG":
            mime_type = "image/jpeg"
        elif fmt == "PNG":
            mime_type = "image/png"
        elif fmt == "WEBP":
            mime_type = "image/webp"
        elif fmt == "GIF":
            mime_type = "image/gif"

    if not mime_type:
        ext = os.path.splitext(image_path)[1].lower()
        if ext in [EXT_JPG, EXT_JPEG]:
            mime_type = "image/jpeg"
        elif ext == ".png":
            mime_type = "image/png"
        elif ext == ".webp":
            mime_type = "image/webp"

    if not mime_type or not mime_type.startswith("image/"):
        logger.warning(
            f"Could not determine mime type for {image_path}, defaulting to application/octet-stream"
        )
        mime_type = "application/octet-stream"

    return [
        {
            "type": "vision",
            "path": image_path,
            "mime_type": mime_type,
            "filename": sanitize_filename(os.path.basename(image_path)),
        }
    ]


@handle_extraction_errors()
def extract_text_from_docx(docx_path: str) -> List[Dict[str, Any]]:
    text_content = []
    try:
        with zipfile.ZipFile(docx_path) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ValueError("Invalid DOCX: Missing word/document.xml")

            with zf.open("word/document.xml") as f:
                context = ET.iterparse(f, events=("end",))
                for _event, elem in context:
                    if elem.tag.endswith("}t") and elem.text:
                        text_content.append(elem.text)
                    elem.clear()

        full_text = "\n".join(text_content)

    except Exception as e:
        logger.warning(f"Fast extraction failed: {e}. Falling back or failing.")
        raise e

    return [
        {
            "type": "text",
            "content": sanitize_text_content(full_text),
            "filename": sanitize_filename(os.path.basename(docx_path)),
        }
    ]


# --- XLSX Helpers ---

def _excel_date_to_string(serial: float) -> str:
    try:
        delta = datetime.timedelta(days=serial)
        return (EXCEL_EPOCH + delta).date().isoformat()
    except Exception:
        return str(serial)


def _col_to_int(col_label: str) -> int:
    num = 0
    for c in col_label.upper():
        if "A" <= c <= "Z":
            num = num * 26 + (ord(c) - ord("A") + 1)
    return num - 1


def _extract_col_from_ref(r_attr: str) -> str:
    match = re.match(r"([A-Za-z]+)", r_attr)
    return match[1].upper() if match else "A"


def _parse_shared_strings(zf: zipfile.ZipFile) -> List[str]:
    shared_strings: List[str] = []

    if "xl/sharedStrings.xml" not in zf.namelist():
        return []

    with zf.open("xl/sharedStrings.xml") as f:
        context = ET.iterparse(f, events=("end",))
        for _, elem in context:
            if elem.tag.endswith("}t") and elem.text:
                shared_strings.append(elem.text)
                if len(shared_strings) > MAX_SHARED_STRINGS_COUNT:
                    raise MemoryError(
                        f"XLSX contains too many unique strings (>{MAX_SHARED_STRINGS_COUNT:,})."
                    )
            if elem.tag.endswith("}si"):
                elem.clear()

    return shared_strings


def _get_cell_value(
    elem: ET.Element, cell_type: str | None, shared_strings: List[str]
) -> str:
    v_tag = elem.find("{*}v")

    if v_tag is not None and v_tag.text:
        raw_val = v_tag.text
        if cell_type == "s":
            return _resolve_shared_string(raw_val, shared_strings)
        if cell_type == "b":
            return "TRUE" if raw_val == "1" else "FALSE"
        return raw_val if cell_type == "str" else _parse_numeric_value(raw_val)

    is_tag = elem.find("{*}is")
    if is_tag is not None:
        t_tag = is_tag.find("{*}t")
        if t_tag is not None and t_tag.text:
            return t_tag.text
    return ""


def _resolve_shared_string(raw_val: str, shared_strings: List[str]) -> str:
    try:
        idx = int(raw_val)
        return shared_strings[idx] if 0 <= idx < len(shared_strings) else "[ERR:REF]"
    except ValueError:
        return "[ERR:IDX]"


def _parse_numeric_value(raw_val: str) -> str:
    try:
        f_val = float(raw_val)
        return str(int(f_val)) if f_val == int(f_val) else f"{f_val:.2f}"
    except ValueError:
        return raw_val


def _finalize_row_to_markdown(
    row_data: Dict[int, str], table_width: int, is_header: bool
) -> str:
    dense_row = [row_data.get(i, "") or "-" for i in range(table_width)]
    line = "| " + " | ".join(dense_row) + " |\n"

    if is_header:
        separator = "| " + " | ".join(["---"] * table_width) + " |\n"
        line += separator

    return line


def _get_column_index(elem: ET.Element, fallback: int) -> int:
    if r_attr := elem.get("r"):
        col_letter = _extract_col_from_ref(r_attr)
        return _col_to_int(col_letter)
    return fallback


def _process_xlsx_sheet(
    zf: zipfile.ZipFile,
    sheet_file: str,
    shared_strings: List[str],
    output_parts: List[str],
    total_chars: int,
) -> tuple[int, bool]:
    row_data: Dict[int, str] = {}
    current_row_index = 0
    table_width = 0
    is_first_valid_row = True

    with zf.open(sheet_file) as f:
        context = ET.iterparse(f, events=("end",))

        for _, elem in context:
            if elem.tag.endswith("}row"):
                result = _handle_row_end(
                    row_data,
                    current_row_index,
                    table_width,
                    is_first_valid_row,
                    output_parts,
                    total_chars,
                )
                (
                    current_row_index,
                    table_width,
                    is_first_valid_row,
                    total_chars,
                    truncated,
                ) = result
                row_data.clear()
                elem.clear()

                if truncated:
                    return total_chars, True
                continue

            if elem.tag.endswith("}c"):
                _handle_cell(elem, row_data, shared_strings)
                elem.clear()

    return total_chars, False


def _handle_row_end(
    row_data: Dict[int, str],
    current_row_index: int,
    table_width: int,
    is_first_valid_row: bool,
    output_parts: List[str],
    total_chars: int,
) -> tuple[int, int, bool, int, bool]:
    current_row_index += 1

    if current_row_index > MAX_XLSX_SHEET_ROWS:
        output_parts.append(f"\n*[TRUNCATED: > {MAX_XLSX_SHEET_ROWS:,} rows]*\n")
        return current_row_index, table_width, is_first_valid_row, total_chars, True

    if not row_data:
        return current_row_index, table_width, is_first_valid_row, total_chars, False

    if is_first_valid_row:
        table_width = min(max(row_data.keys()) + 1, MAX_COL_WIDTH)

    line = _finalize_row_to_markdown(row_data, table_width, is_first_valid_row)
    if is_first_valid_row:
        is_first_valid_row = False

    if total_chars + len(line) > MAX_XLSX_TEXT_OUTPUT:
        output_parts.append("\n*[TRUNCATED: Output Size Limit]*\n")
        return current_row_index, table_width, is_first_valid_row, total_chars, True

    output_parts.append(line)
    total_chars += len(line)
    return current_row_index, table_width, is_first_valid_row, total_chars, False


def _handle_cell(
    elem: ET.Element, row_data: Dict[int, str], shared_strings: List[str]
) -> None:
    col_idx = _get_column_index(elem, len(row_data))

    if col_idx >= MAX_COL_WIDTH:
        return

    cell_type = elem.get("t")
    cell_val = _get_cell_value(elem, cell_type, shared_strings)
    if clean_val := cell_val.strip().replace("|", "/"):
        row_data[col_idx] = clean_val


@handle_extraction_errors()
def extract_text_from_xlsx(xlsx_path: str) -> List[Dict[str, Any]]:
    if not zipfile.is_zipfile(xlsx_path):
        raise ValueError("File is not a valid zip/xlsx archive")

    try:
        return _extract_xlsx_content(xlsx_path)
    except zipfile.BadZipFile:
        logger.error(f"Bad zip file: {xlsx_path}")
        return [_make_error_result(xlsx_path, "Corrupted or invalid XLSX file")]
    except MemoryError:
        raise
    except Exception as e:
        logger.error(f"Error extracting XLSX {xlsx_path}: {e}", exc_info=True)
        return [_make_error_result(xlsx_path, f"Extraction failed: {str(e)}")]


def _extract_xlsx_content(xlsx_path: str) -> List[Dict[str, Any]]:
    output_parts: List[str] = []
    total_chars = 0

    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings = _load_shared_strings_safe(zf, xlsx_path)
        if shared_strings is None:
            return [
                _make_error_result(
                    xlsx_path, "Memory limit exceeded parsing shared strings"
                )
            ]

        sheet_files = sorted(
            [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet")]
        )

        if not sheet_files:
            return [_make_error_result(xlsx_path, "No worksheets found in Excel file.")]

        for sheet_file in sheet_files:
            sheet_name = os.path.basename(sheet_file).replace(".xml", "")
            output_parts.append(f"\n## Sheet: {sheet_name}\n\n")

            total_chars, truncated = _process_xlsx_sheet(
                zf, sheet_file, shared_strings, output_parts, total_chars
            )
            if truncated:
                break

    return [
        {
            "type": "text",
            "content": sanitize_text_content("".join(output_parts)),
            "filename": sanitize_filename(os.path.basename(xlsx_path)),
        }
    ]


def _load_shared_strings_safe(zf: zipfile.ZipFile, xlsx_path: str) -> List[str] | None:
    try:
        return _parse_shared_strings(zf)
    except MemoryError as e:
        logger.warning(f"Rejected XLSX {xlsx_path}: {e}")
        return None


def _make_error_result(xlsx_path: str, message: str) -> Dict[str, Any]:
    return {
        "type": "error",
        "filename": sanitize_filename(os.path.basename(xlsx_path)),
        "message": message,
    }


@handle_extraction_errors()
def extract_text_from_txt(txt_path: str) -> List[Dict[str, Any]]:
    MAX_TXT_SIZE = 50 * 1024 * 1024
    file_size = os.path.getsize(txt_path)
    if file_size > MAX_TXT_SIZE:
        logger.warning(
            f"Text file {txt_path} is too large ({file_size} bytes). Skipping."
        )
        return [
            {
                "type": "error",
                "filename": sanitize_filename(os.path.basename(txt_path)),
                "message": f"File too large ({file_size:,} bytes, max {MAX_TXT_SIZE:,} bytes)",
            }
        ]

    with open(txt_path, "rb") as f:
        raw_bytes = f.read()

    detection_result = from_bytes(raw_bytes)
    best_match = detection_result.best()

    if best_match is not None:
        content = str(best_match)
        del raw_bytes
    else:
        content = None
        for encoding in ("utf-8-sig", "utf-16", "utf-8", "latin-1", "cp1252"):
            try:
                content = raw_bytes.decode(encoding)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        del raw_bytes

    if content is None:
        logger.warning(f"Could not decode {txt_path} with any known encoding")
        return [
            {
                "type": "error",
                "filename": sanitize_filename(os.path.basename(txt_path)),
                "message": "File encoding not supported",
            }
        ]

    return [
        {
            "type": "text",
            "content": sanitize_text_content(content),
            "filename": sanitize_filename(os.path.basename(txt_path)),
        }
    ]


# --- EML Processing ---

def _decode_attachment_payload(
    payload: Any, original_filename: str
) -> tuple[bytes | None, str]:
    if isinstance(payload, bytes):
        return payload, "ok"

    payload = payload.strip()

    if len(payload) > MAX_B64_STRING_LENGTH:
        return None, "size_exceeded"

    payload = payload.translate(str.maketrans("", "", string.whitespace))

    mod = len(payload) % 4
    if mod == 1:
        return None, "decode_failed"
    elif mod == 2:
        payload += "=="
    elif mod == 3:
        payload += "="

    try:
        return base64.b64decode(payload, validate=True), "ok"
    except binascii.Error:
        return None, "decode_failed"


def _should_skip_tiny_image(
    decoded_payload: bytes, ext: str, original_filename: str, eml_path: str
) -> bool:
    if len(decoded_payload) >= TINY_IMAGE_THRESHOLD_BYTES:
        return False

    if ext not in TINY_IMAGE_EXTENSIONS:
        return False

    try:
        with Image.open(io.BytesIO(decoded_payload)) as img:
            width, height = img.size
            if width < TINY_IMAGE_DIMENSION_PX and height < TINY_IMAGE_DIMENSION_PX:
                return True
    except Exception as e:
        logger.warning(
            f"Could not check dimensions of small image {original_filename}: {e}"
        )

    return False


def _save_and_process_attachment(
    decoded_payload: bytes,
    original_filename: str,
    upload_folder: str,
    depth: int,
) -> List[Dict[str, Any]]:
    safe_filename = sanitize_filename(original_filename) or "attachment.bin"
    unique_prefix = uuid.uuid4().hex[:8]
    safe_filename = f"{unique_prefix}_{safe_filename}"
    local_path = os.path.join(upload_folder, safe_filename)

    with open(local_path, "wb") as f:
        f.write(decoded_payload)

    if not os.path.exists(local_path):
        return []

    attachment_parts = process_uploaded_file(local_path, upload_folder, depth=depth + 1)
    return (
        attachment_parts if isinstance(attachment_parts, list) else [attachment_parts]
    )


def _process_single_attachment(
    attachment: Dict[str, Any],
    eml_path: str,
    upload_folder: str,
    depth: int,
) -> List[Dict[str, Any]]:
    original_filename = attachment.get("filename") or "untitled_attachment"
    _, ext = os.path.splitext(original_filename)
    ext = ext.lower()

    if ext in EXCLUDED_EXTENSIONS:
        return []

    payload = attachment.get("payload", "")
    if not payload:
        return []

    decoded_payload, decode_status = _decode_attachment_payload(
        payload, original_filename
    )
    if decode_status == "size_exceeded":
        return [
            {
                "type": "error",
                "filename": original_filename,
                "message": f"Attachment too large (>{MAX_ATTACHMENT_SIZE_BYTES // (1024*1024)}MB)",
            }
        ]
    if decode_status == "decode_failed" or decoded_payload is None:
        return []

    if len(decoded_payload) > MAX_ATTACHMENT_SIZE_BYTES:
        return [
            {
                "type": "error",
                "filename": original_filename,
                "message": f"Attachment too large (>{MAX_ATTACHMENT_SIZE_BYTES // (1024*1024)}MB)",
            }
        ]

    if _should_skip_tiny_image(decoded_payload, ext, original_filename, eml_path):
        return []

    try:
        return _save_and_process_attachment(
            decoded_payload, original_filename, upload_folder, depth
        )
    except Exception as e:
        logger.error(f"Error processing attachment {original_filename}: {e}")
        return []


@handle_extraction_errors()
def process_eml_file(
    eml_path: str, upload_folder: str, depth: int = 0
) -> List[Dict[str, Any]]:
    if depth > MAX_RECURSION_DEPTH:
        return [
            {
                "type": "error",
                "filename": os.path.basename(eml_path),
                "message": f"Max recursion depth ({MAX_RECURSION_DEPTH}) reached",
            }
        ]

    mail = mailparser.parse_from_file(eml_path)
    all_parts: List[Dict[str, Any]] = []

    text_content, email_metadata = _extract_eml_body(mail)

    sender = email_metadata.get("sender")
    if sender:
        text_content = f"From: {sender}\n\n{text_content}"

    all_parts.append(
        {
            "type": "text",
            "content": sanitize_text_content(text_content),
            "filename": f"{sanitize_filename(os.path.basename(eml_path))} (body)",
            "original_filetype": "eml",
            "email_metadata": email_metadata,
        }
    )

    for i, attachment in enumerate(mail.attachments):
        if i >= MAX_EML_ATTACHMENTS:
            all_parts.append(
                {
                    "type": "warning",
                    "filename": os.path.basename(eml_path),
                    "message": f"Remaining attachments skipped (scanned {MAX_EML_ATTACHMENTS} items)",
                }
            )
            break

        attachment_parts = _process_single_attachment(
            attachment, eml_path, upload_folder, depth
        )
        all_parts.extend(attachment_parts)

    return all_parts

# Helper for EML extraction that calls the utility
def _extract_eml_body(mail: Any) -> tuple[str, dict]:
    # Get raw text content
    if mail.text_plain:
        raw_text = "\n".join(mail.text_plain)
        content_type = "text/plain"
    elif mail.text_html:
        raw_html = "\n".join(mail.text_html)
        raw_text = strip_html(raw_html)
        content_type = "text/plain"
    else:
        raw_text = mail.body or ""
        content_type = "text/plain"

    sender_email = None
    try:
        if mail.from_ and len(mail.from_) > 0:
            sender = mail.from_[0]
            # mailparser sender: ('Name', 'email')
            sender_email = (
                sender[1] if isinstance(sender, tuple) and len(sender) > 1 else None
            )
    except Exception:
        pass

    return clean_email_body(raw_text, content_type, sender_email)


def _compute_content_hash(filepath: str) -> str | None:
    try:
        with open(filepath, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except Exception:
        return None


def _add_content_hash_to_items(
    items: List[Dict[str, Any]], content_hash: str | None
) -> List[Dict[str, Any]]:
    if not content_hash:
        return items
    for item in items:
        if isinstance(item, dict) and item.get("type") in ("vision", "text"):
            item["content_hash"] = content_hash
    return items


def process_uploaded_file(
    filepath: str, upload_folder: str, depth: int = 0
) -> List[Dict[str, Any]]:
    _, ext = os.path.splitext(filepath)
    ext = ext.lower()

    processors = {
        ".pdf": prepare_pdf_for_llm,
        EXT_PNG: prepare_image_for_llm,
        EXT_JPG: prepare_image_for_llm,
        EXT_JPEG: prepare_image_for_llm,
        EXT_WEBP: prepare_image_for_llm,
        EXT_GIF: prepare_image_for_llm,
        ".docx": extract_text_from_docx,
        ".xlsx": extract_text_from_xlsx,
        ".txt": extract_text_from_txt,
    }

    if ext == ".eml":
        return process_eml_file(filepath, upload_folder, depth=depth)

    content_hash = _compute_content_hash(filepath)

    if processor := processors.get(ext):
        result = processor(filepath)
        result = [result] if isinstance(result, dict) else result
        return _add_content_hash_to_items(result, content_hash)

    return [
        {
            "type": "unsupported",
            "filename": os.path.basename(filepath),
            "message": f"Unsupported file type: {ext}",
        }
    ]
