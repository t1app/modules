"""A file that a stranger sent, told by its content and never by its name or by what the browser
says of it. Only what is listed here is let in, and it gets the ending that its content has:

- **pictures** (JPEG, PNG, WebP, GIF), decoded and saved again, so that nothing of a photo's hidden
  data stays (where it was taken, by whom). AVIF and HEIC are refused: their files can hold more
  pixels than they say, and the decoder believes the inner size;
- **PDF**, by its first bytes;
- **office documents** of today (Word, Excel, PowerPoint, OpenDocument) without macros. Such a file
  is a zip: only its list of contents is read, within limits, and nothing is unpacked but one small
  part that names the kind. One whose contents would unpack to more than UNPACKED_MAX is refused.
  The old formats (.doc, .xls, .ppt) can hide macros that only a parser would find: refused;
- **plain text** in UTF-8.

It isn't searched for viruses: a PDF or a document may still hold what its reader has a flaw for."""

import io
import re
import struct
import unicodedata
import zipfile
from pathlib import PurePosixPath

from django.core.files.base import ContentFile

from takeone_core.contracts.files import Checked, NotTaken

NAME_MAX = 80  # characters of a name, without its ending
UNPACKED_MAX = 200 * 1024 * 1024
ENTRIES_MAX = 2000
DIRECTORY_MAX = 1024 * 1024
TYPES_MAX = 1024 * 1024  # the part of an office document that names its kind

_END = b"PK\x05\x06"
_END_SIZE = 22
_ZIP64 = b"PK\x06\x07"
_ZIP64_SIZE = 20
_ENCRYPTED = 0x1

_TYPES = "[Content_Types].xml"
_MAIN = b"application/vnd.openxmlformats-officedocument."
_OFFICE = {
    _MAIN + b"wordprocessingml.document.main+xml": ".docx",
    _MAIN + b"spreadsheetml.sheet.main+xml": ".xlsx",
    _MAIN + b"presentationml.presentation.main+xml": ".pptx",
}
_OPEN = {
    b"application/vnd.oasis.opendocument.text": ".odt",
    b"application/vnd.oasis.opendocument.spreadsheet": ".ods",
    b"application/vnd.oasis.opendocument.presentation": ".odp",
}
_MACROS = (b"macroenabled", b"vbaproject")

_PICTURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")
_SAME = {".jpeg": ".jpg"}  # another ending of the same kind
_NOT_TEXT = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_NOT_IN_A_NAME = re.compile(r'[/\\:*?"<>|]')


def check(upload, most: int) -> Checked:
    """`upload` (a Django UploadedFile) of at most `most` bytes, as it may be kept: or NotTaken."""
    if upload.size is not None and upload.size > most:
        raise NotTaken("size")
    upload.seek(0)
    data = upload.read(most + 1)
    if len(data) > most:
        raise NotTaken("size")
    if not data:
        raise NotTaken("type")
    ending, data = _told(data)
    return Checked(_name(upload.name or "", ending), ContentFile(data))


def _told(data: bytes) -> tuple[str, bytes]:
    """The ending of its kind, and its bytes as they may be kept."""
    if data.startswith(_PICTURES) or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return _picture(data)
    if data.startswith(b"%PDF-"):
        return ".pdf", data
    if data.startswith(b"PK\x03\x04"):
        return _document(data), data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise NotTaken("type") from None
    if _NOT_TEXT.search(text):
        raise NotTaken("type")
    return ".txt", data


def _picture(data: bytes) -> tuple[str, bytes]:
    from takeone_core.media.images import MediaRejected, cleaned_file

    try:
        cleaned, _mime, _focal = cleaned_file(ContentFile(data), "picture")
    except MediaRejected:
        raise NotTaken("type") from None
    return PurePosixPath(cleaned.name).suffix, cleaned.read()


def _document(data: bytes) -> str:
    """Which office document the zip is."""
    _check_directory(data)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            parts = archive.infolist()
            names = [part.filename for part in parts]
            if (
                len(parts) > ENTRIES_MAX
                or len(set(names)) != len(names)  # which one would the reader take?
                or sum(part.file_size for part in parts) > UNPACKED_MAX
                or any(part.flag_bits & _ENCRYPTED for part in parts)
            ):
                raise NotTaken("type")
            if _TYPES in names:
                return _of_office(_read(archive, _TYPES))
            if "mimetype" in names and not any(
                name.startswith(("Basic/", "Scripts/")) for name in names
            ):
                return _OPEN[_read(archive, "mimetype")]
    except (zipfile.BadZipFile, KeyError, ValueError, NotImplementedError, EOFError, OSError):
        pass
    raise NotTaken("type")


def _check_directory(data: bytes) -> None:
    """Refuse a zip whose list of contents is too long, before zipfile holds it in memory. The end
    record must be the file's end, where every reader looks first."""
    at = data.rfind(_END, -(_END_SIZE + 0xFFFF))
    if at < 0 or len(data) - at < _END_SIZE:
        raise NotTaken("type")
    entries, directory = struct.unpack_from("<HL", data, at + 10)
    [comment] = struct.unpack_from("<H", data, at + 20)
    if (
        at + _END_SIZE + comment != len(data)
        or entries > ENTRIES_MAX
        or directory > DIRECTORY_MAX
        # A second end record for zips of over 4 GB, which would be believed instead.
        or data[max(0, at - _ZIP64_SIZE) :][:4] == _ZIP64
    ):
        raise NotTaken("type")


def _read(archive: zipfile.ZipFile, name: str) -> bytes:
    part = archive.getinfo(name)
    if part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise NotTaken("type")
    if part.file_size > TYPES_MAX:
        raise NotTaken("type")
    with archive.open(part) as file:  # never past the size its header says
        return file.read(TYPES_MAX)


def _of_office(types: bytes) -> str:
    if not any(macro in types.lower() for macro in _MACROS):
        for main, ending in _OFFICE.items():
            if b'"' + main + b'"' in types:
                return ending
    raise NotTaken("type")


def _name(given: str, ending: str) -> str:
    """The name for people, with the ending of what it is: `cv.exe` that is a PDF is
    `cv.exe.pdf`. Without the characters that can't be seen, or that turn the writing round so
    that an ending reads as another."""
    given = unicodedata.normalize("NFC", given)
    shown = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in given)
    shown = " ".join(_NOT_IN_A_NAME.sub(" ", shown).split()).strip(". ")
    stem, dot, last = shown.rpartition(".")
    said = f".{last.lower()}" if dot else ""
    if _SAME.get(said, said) == ending:
        shown = stem
    return f"{shown[:NAME_MAX].strip('. ') or 'file'}{ending}"
