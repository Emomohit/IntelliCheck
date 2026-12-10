"""Digital Document Integrity Passport: SHA-256, unique ID, signed QR token."""
import base64
import hashlib
import io
import uuid

import qrcode
import qrcode.image.svg
from django.core import signing

SALT = 'intellicheck.passport.v1'


def sha256_of(file):
    """Stream a Django UploadedFile and return (hex digest, size)."""
    h = hashlib.sha256()
    size = 0
    file.seek(0)
    for chunk in iter(lambda: file.read(1024 * 1024), b''):
        h.update(chunk)
        size += len(chunk)
    file.seek(0)
    return h.hexdigest(), size


def new_passport_id():
    return 'IC-' + uuid.uuid4().hex[:12].upper()


def make_token(passport_id, sha256, filename, issued_iso):
    """Tamper-proof token (HMAC-signed with SECRET_KEY); verifiable without a DB."""
    return signing.dumps(
        {'id': passport_id, 'h': sha256, 'n': filename, 't': issued_iso}, salt=SALT, compress=True
    )


def read_token(token):
    """Return payload dict, or None if forged/corrupt."""
    try:
        return signing.loads(token, salt=SALT)
    except signing.BadSignature:
        return None


def qr_svg_data_uri(url):
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return 'data:image/svg+xml;base64,' + base64.b64encode(buf.getvalue()).decode()
