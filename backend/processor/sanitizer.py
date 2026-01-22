import io
import os
import re
import logging
from html.parser import HTMLParser
from typing import Set

logger = logging.getLogger(__name__)

# --- Security Constants ---
MAX_RECURSION_DEPTH = 3
MAX_EML_ATTACHMENTS = 20  # Prevent inode exhaustion attacks
MAX_ATTACHMENT_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_B64_STRING_LENGTH = int(MAX_ATTACHMENT_SIZE_BYTES * 1.35)  # ~33.75 MB (b64 overhead)
TINY_IMAGE_THRESHOLD_BYTES = 5 * 1024  # 5 KB
TINY_IMAGE_DIMENSION_PX = 100

# --- Image Extension Constants ---
EXT_JPG = ".jpg"
EXT_JPEG = ".jpeg"
EXT_PNG = ".png"
EXT_WEBP = ".webp"
EXT_GIF = ".gif"
IMAGE_EXTENSIONS_FOR_LLM: Set[str] = {EXT_PNG, EXT_JPG, EXT_JPEG, EXT_WEBP, EXT_GIF}
TINY_IMAGE_EXTENSIONS: Set[str] = {EXT_PNG, EXT_JPG, EXT_JPEG, EXT_GIF, EXT_WEBP}
EXCLUDED_EXTENSIONS: Set[str] = {
    ".gif",
    ".mp4",
    ".avi",
    ".mov",
    ".mkv",
    ".webm",
    ".exe",
    ".bin",
}

# --- HTML Stripper (stdlib - safer than regex) ---
class _MLStripper(HTMLParser):
    """Safe HTML tag stripper using stdlib (avoids regex parsing HTML)."""

    def __init__(self) -> None:
        super().__init__()
        self._text = io.StringIO()
        self.convert_charrefs = True

    def handle_data(self, d: str) -> None:
        self._text.write(d)

    def get_data(self) -> str:
        return self._text.getvalue()


def strip_html(html_content: str) -> str:
    """Removes HTML tags using a proper parser."""
    try:
        s = _MLStripper()
        s.feed(html_content)
        return s.get_data().strip()
    except Exception:
        # Fallback if parser chokes
        return re.sub(r"<[^>]+>", "", html_content).strip()


def sanitize_filename(filename: str) -> str:
    """
    Sanitizes a filename to prevent path traversal and remove dangerous characters.
    Keeps alphanumeric, dots, dashes, and underscores.
    """
    # Remove path components
    filename = os.path.basename(filename)
    # Replace anything that isn't alphanumeric, ., -, or _
    filename = re.sub(r"[^a-zA-Z0-9._-]", "_", filename)
    return filename


def sanitize_text_content(content: str) -> str:
    """
    Sanitizes extracted text content for safe storage.
    Removes NULL bytes (\x00).
    """
    return content.replace("\x00", "") if content else content
