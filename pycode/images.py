"""Images: validating files, building OpenAI-style content parts, and keeping base64 out of saved sessions.

In the conversation a message keeps its images in `_images` (see vision.py). In a request, a user message that carries
images has list content:
    [{"type": "text", "text": "<prompt>"},
     {"type": "text", "text": "[attached image: a.png]"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}, ...]
Saved sessions hold a text note "[image: a.png, 123 KB]" instead (no bytes); list content from older files is made safe
the same way, so a resumed session never sends a placeholder as an image.
"""
import base64
import io
import re
import struct
from collections import namedtuple
from pathlib import Path

from .errors import ToolError, repair_hint

MAX_IMAGE_BYTES = 5 * 1024 * 1024       # per image, after any downscaling
MAX_SOURCE_BYTES = 25 * 1024 * 1024     # never even read a bigger file
MAX_IMAGES = 3                          # per prompt
DOWNSCALE_TRIES = 8

EXT_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
LABEL = {"image/png": "PNG", "image/jpeg": "JPEG", "image/gif": "GIF", "image/webp": "WebP"}
NOT_VISION = "this model can't view images, or image sending is off (/vision)"

Image = namedtuple("Image", "name mime data note")     # note: '' or e.g. 'downscaled from 8.1 MB'



class ToolText(str):
    """A tool result (plain text) that also has images for the model."""
    def __new__(cls, text, imgs):
        self = super().__new__(cls, text)
        self.images = list(imgs)
        return self


_LABEL_RE = re.compile(r"^\[attached image: (.+)\]$")


def sniff(head):
    """MIME type from the first bytes (magic numbers), or None."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def has_image_ext(path):
    return Path(path).suffix.lower() in EXT_MIME


def size_label(n):
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{max(1, round(n / 1024))} KB"


# -- dimensions (cheap, best effort) -------------------------------------------------------
def dimensions(data):
    """(width, height) read from the header bytes, or None."""
    try:
        mime = sniff(data[:16])
        if mime == "image/png" and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if mime == "image/gif":
            return struct.unpack("<HH", data[6:10])
        if mime == "image/jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg = struct.unpack(">H", data[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return (w, h)
                i += 2 + seg
        if mime == "image/webp":
            kind = data[12:16]
            if kind == b"VP8X":
                return (1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little"))
            if kind == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return (1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF))
            if kind == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return (w & 0x3FFF, h & 0x3FFF)
    except (struct.error, IndexError):
        pass
    return None


def describe_file(path):
    """One short line for read_file on an image: type, dimensions if cheaply known, size."""
    p = Path(path)
    size = p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(65536)
    mime = sniff(head)
    if mime is None:
        return None
    dims = dimensions(head)
    where = f", {dims[0]}x{dims[1]} pixels" if dims else ""
    return f"{p.name}: {LABEL[mime]} image{where}, {size_label(size)}. This is an image file, not text, so its bytes are not shown."


# -- loading ------------------------------------------------------------------------------
def _downscale(data, mime, name):
    """Shrink with Pillow until under MAX_IMAGE_BYTES. Returns (data, mime). Raises ToolError."""
    try:
        from PIL import Image as PILImage
    except ImportError:
        raise ToolError(f"{name} is {size_label(len(data))}, over the {MAX_IMAGE_BYTES // (1024 * 1024)} MB limit. "
                        "Shrinking it needs Pillow, which is part of a normal pycode install but could not be imported, so this "
                        f"install is broken or partial. {repair_hint('Pillow')} Or resize the image yourself.")
    try:
        img = PILImage.open(io.BytesIO(data))
        img.load()
        out_mime = "image/jpeg" if mime == "image/jpeg" else ("image/webp" if mime == "image/webp" else "image/png")
        fmt = {"image/jpeg": "JPEG", "image/webp": "WEBP", "image/png": "PNG"}[out_mime]
        if fmt == "JPEG" and img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        for _ in range(DOWNSCALE_TRIES):
            w, h = img.size
            img = img.resize((max(1, int(w * 0.7)), max(1, int(h * 0.7))))
            buf = io.BytesIO()
            img.save(buf, format=fmt)
            if buf.tell() <= MAX_IMAGE_BYTES:
                return buf.getvalue(), out_mime
    except ToolError:
        raise
    except Exception as e:            # corrupt data, decompression bomb, unsupported mode ...
        raise ToolError(f"{name} is over the size limit and could not be shrunk ({type(e).__name__}).")
    raise ToolError(f"{name} is still over {MAX_IMAGE_BYTES // (1024 * 1024)} MB after shrinking it; please resize it.")


def load(path, name=None):
    """Validate and read an image file. Raises ToolError with a clear message."""
    p = Path(path)
    name = name or p.name
    try:
        size = p.stat().st_size
    except OSError as e:
        raise ToolError(f"{name}: could not read ({type(e).__name__}).")
    if size > MAX_SOURCE_BYTES:
        raise ToolError(f"{name} is {size_label(size)}, too large to attach (limit for reading is {MAX_SOURCE_BYTES // (1024 * 1024)} MB).")
    try:
        data = p.read_bytes()
    except OSError as e:
        raise ToolError(f"{name}: could not read ({type(e).__name__}).")
    mime = sniff(data[:16])
    if mime is None:
        raise ToolError(f"{name} is not a PNG, JPEG, GIF or WebP image (its contents don't match); not attached.")
    claimed = EXT_MIME.get(p.suffix.lower())
    if claimed and claimed != mime:
        raise ToolError(f"{name} has a {p.suffix} name but its contents are {LABEL[mime]}; rename it so they agree. Not attached.")
    note = ""
    if len(data) > MAX_IMAGE_BYTES:
        before = len(data)
        data, mime = _downscale(data, mime, name)
        note = f"downscaled from {size_label(before)}"
    return Image(name, mime, data, note)


def data_url(img):
    return f"data:{img.mime};base64," + base64.b64encode(img.data).decode("ascii")


def build_content(text, imgs):
    """Message content for a prompt with images: text part, then a label and an image part per image."""
    parts = [{"type": "text", "text": text}]
    for img in imgs:
        parts.append({"type": "text", "text": f"[attached image: {img.name}]"})
        parts.append({"type": "image_url", "image_url": {"url": data_url(img)}})
    return parts


# -- sessions -----------------------------------------------------------------------------
def is_image_part(part):
    return isinstance(part, dict) and part.get("type") in ("image_url", "image")


def _url_of(part):
    iu = part.get("image_url")
    return (iu.get("url") if isinstance(iu, dict) else iu) or ""


def _placeholder(name, url):
    size = ""
    if isinstance(url, str) and url.startswith("data:") and ";base64," in url:
        size = ", " + size_label(len(url.split(";base64,", 1)[1]) * 3 // 4)
    return f"[image: {name or 'image'}{size}]"


def strip_content(content):
    """Content with image bytes replaced by text placeholders. Strings pass through; all-text lists become a string."""
    if not isinstance(content, list):
        return content
    out = []
    for part in content:
        if is_image_part(part):
            label = None
            if out and isinstance(out[-1], dict) and out[-1].get("type") == "text":
                m = _LABEL_RE.match(str(out[-1].get("text", "")))
                if m:
                    label = m.group(1)
                    out.pop()
            out.append({"type": "text", "text": _placeholder(label, _url_of(part))})
        else:
            out.append(part)
    if all(isinstance(p, dict) and p.get("type") == "text" for p in out):
        return "\n".join(str(p.get("text", "")) for p in out)
    return out


def strip_for_save(messages):
    """Copies of the messages that are safe to write to disk (no base64). The live messages are not touched."""
    out = []
    for m in messages:
        if isinstance(m, dict) and isinstance(m.get("content"), list):
            m = dict(m, content=strip_content(m["content"]))
        if isinstance(m, dict) and "_images" in m:
            notes = [_placeholder(i.name, data_url(i)) for i in m["_images"]]
            if m.get("role") == "tool":
                notes.append("[The images were not saved; read the file again to see them.]")
            m = {k: v for k, v in m.items() if k != "_images"}
            m["content"] = "\n".join([str(m.get("content") or "")] + notes)
        out.append(m)
    return out


def sanitize_loaded(messages):
    """Make list content from a session file safe: an image part without real image data becomes a text placeholder."""
    out = []
    for m in messages:
        if isinstance(m, dict) and "_images" in m:      # only the running program makes these
            m = {k: v for k, v in m.items() if k != "_images"}
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list):
            fixed = []
            for part in content:
                if is_image_part(part) and not str(_url_of(part)).startswith("data:image/"):
                    fixed.append({"type": "text", "text": "[image: no longer available]"})
                elif isinstance(part, dict) and part.get("type") in ("text", "image_url", "image"):
                    fixed.append(part)
                else:
                    fixed.append({"type": "text", "text": str(part)[:2000]})
            m = dict(m, content=strip_content(fixed) if not any(is_image_part(p) for p in fixed) else fixed)
        out.append(m)
    return out
