"""Where the output of a version's build is: `t/<schema>/builds/<key>/live/` in the media
storage (D2). Only a deploy stores one. The key is 32 random hex characters, new for each build.

The output's paths come from the build service, which ran the site's own code, so every
path is checked again (`output_path_ok`, the service's own rules) before it becomes a
storage key.
"""

import mimetypes
import re
import secrets

from takeone_core.media.storage import delete_under, media_prefix, read_file, write_new_files

SCHEMA_RE = re.compile(r"^[a-z0-9_]+\Z")
KEY_RE = re.compile(r"^[0-9a-f]{32}\Z")
PREFIX_RE = re.compile(r"^t/[a-z0-9_]+/builds/[0-9a-f]{32}/live/\Z")
# One part of an output path: the build service's own rule (takeone_sitebuild.untrusted.
# OUTPUT_SEGMENT; platform/tests/test_build_output_paths.py checks they agree).
OUTPUT_SEGMENT_RE = re.compile(r"[A-Za-z0-9._@~+-]+")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}
DEFAULT_CONTENT_TYPE = "application/octet-stream"


def output_prefix(schema: str, key: str) -> str:
    """`t/<schema>/builds/<key>/live/`."""
    if not SCHEMA_RE.match(schema) or not KEY_RE.match(key):
        raise ValueError(f"Not a build's place: {schema!r}, {key!r}.")
    return f"t/{schema}/builds/{key}/live/"


def new_output_prefix() -> str:
    """Where the current business's next output goes."""
    return f"{media_prefix()}builds/{secrets.token_hex(16)}/live/"


def content_type(path: str) -> str:
    dot = path.rfind(".")
    extension = path[dot:].lower() if dot > path.rfind("/") else ""
    return CONTENT_TYPES.get(extension) or mimetypes.guess_type(path)[0] or DEFAULT_CONTENT_TYPE


def output_path_ok(path: str) -> bool:
    """A file's path inside one output (`index.html`, `assets/app-x.js`): parts that are
    not empty, `.` or `..`, each plain."""
    return all(
        part not in ("", ".", "..") and OUTPUT_SEGMENT_RE.fullmatch(part)
        for part in path.split("/")
    )


def own_output(prefix: str) -> bool:
    """Whether `prefix` is an output of the current business (`t/<this schema>/builds/
    <key>/live/`). Never true in the platform schema, so one business's code path can't reach
    another's outputs."""
    if not PREFIX_RE.match(prefix):
        return False
    try:
        return prefix.startswith(media_prefix() + "builds/")
    except RuntimeError:  # the platform (public) schema has no outputs
        return False


def _key(prefix: str, path: str) -> str | None:
    """The storage key of `path` under one of this business's output prefixes, or None if
    either isn't safe."""
    if not own_output(prefix) or not output_path_ok(path):
        return None
    return prefix + path


def store_output(prefix: str, files: dict[str, bytes]) -> None:
    """Store one output (`{"index.html": b"...", "assets/app-x.js": b"..."}`) under
    `prefix`, a new one (new_output_prefix). Raises ValueError, storing nothing, on an unsafe
    path or a prefix that isn't this business's."""
    keys = {path: _key(prefix, path) for path in files}
    unsafe = sorted(path for path, key in keys.items() if key is None)
    if unsafe:
        raise ValueError(f"Refusing to store build output {prefix!r}: {unsafe[:5]!r}.")
    write_new_files({keys[path]: (data, content_type(path)) for path, data in files.items()})


def read_output(prefix: str, path: str) -> bytes | None:
    """One file of an output, or None if it doesn't exist, the path isn't a safe one
    (`..`, empty parts, odd characters) or the prefix isn't this business's."""
    key = _key(prefix, path)
    return read_file(key) if key is not None else None


def delete_output(prefix: str) -> None:
    """Delete one output of this business: a `t/<this schema>/builds/<key>/live/` prefix,
    nothing else (ValueError)."""
    if not own_output(prefix):
        raise ValueError(f"Refusing to delete build output {prefix!r}.")
    delete_under(prefix)
