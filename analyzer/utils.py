import re
import zipfile
from pathlib import Path

import pymupdf
from django.conf import settings
from docx import Document


ALLOWED_EXTENSIONS = {'.pdf', '.docx', '.txt'}

# MIME types browsers commonly send for each extension. The file signature
# (magic bytes) is checked as well, because the browser-supplied type can be
# missing or wrong.
ALLOWED_MIME_TYPES = {
    '.pdf': {'application/pdf', 'application/x-pdf', 'application/octet-stream'},
    '.docx': {
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/zip',
        'application/x-zip-compressed',
        'application/octet-stream',
    },
    '.txt': {'text/plain', 'application/octet-stream'},
}


def sanitize_filename(name, max_length=200):
    """Return a safe display/storage version of an uploaded filename."""
    name = Path(str(name or '')).name  # strip any client-side path
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', '_', name).strip(' .')
    if not name:
        name = 'document'
    if len(name) > max_length:
        stem, suffix = Path(name).stem, Path(name).suffix
        name = stem[: max_length - len(suffix)] + suffix
    return name


def validate_upload(file):
    """Validate extension, size, MIME type and file signature.

    Raises ValueError with a user-friendly message if the file is not allowed.
    """
    if file is None:
        raise ValueError("Please upload a document.")

    extension = Path(file.name or '').suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file type. Please upload a PDF, DOCX or TXT file.")

    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if file.size is None or file.size == 0:
        raise ValueError("The uploaded file is empty.")
    if file.size > max_bytes:
        raise ValueError(
            f"The file is too large. Maximum allowed size is {settings.MAX_UPLOAD_SIZE_MB} MB."
        )

    content_type = (getattr(file, 'content_type', '') or '').split(';')[0].strip().lower()
    if content_type and content_type not in ALLOWED_MIME_TYPES[extension]:
        raise ValueError("The file type does not match its extension. Please upload a valid file.")

    file.seek(0)
    head = file.read(8192)
    file.seek(0)

    if extension == '.pdf':
        if not head.startswith(b'%PDF'):
            raise ValueError("This file does not look like a valid PDF document.")
    elif extension == '.docx':
        if not head.startswith(b'PK'):
            raise ValueError("This file does not look like a valid DOCX document.")
        try:
            with zipfile.ZipFile(file) as archive:
                if 'word/document.xml' not in archive.namelist():
                    raise ValueError("This file does not look like a valid DOCX document.")
        except zipfile.BadZipFile:
            raise ValueError("This file does not look like a valid DOCX document.")
        finally:
            file.seek(0)
    elif extension == '.txt':
        if b'\x00' in head and not head.startswith((b'\xff\xfe', b'\xfe\xff')):
            raise ValueError("This text file appears to be binary or uses an unsupported encoding.")

    return extension


def extract_text(file):
    extension = Path(file.name).suffix.lower()

    if extension == '.txt':
        raw = file.read()
        if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
            return raw.decode('utf-16', errors='ignore')
        return raw.decode('utf-8-sig', errors='ignore')

    elif extension == '.pdf':
        text = ""
        pdf = pymupdf.open(stream=file.read(), filetype="pdf")

        for page in pdf:
            text += page.get_text()

        pdf.close()
        return text

    elif extension == '.docx':
        document = Document(file)
        return "\n".join(
            paragraph.text for paragraph in document.paragraphs
        )

    else:
        raise ValueError("Unsupported file format")
