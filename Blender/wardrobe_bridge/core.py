"""Shared helpers: issue collection, path safety, deterministic JSON, tiny PNG codec."""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import zlib

SEVERITIES = ("info", "warning", "error", "blocking")


class BridgeError(Exception):
    """Invalid configuration or unusable input. The message is user-facing."""


class Issues:
    """Ordered list of findings. ``blocking`` means the handoff must not be used."""

    def __init__(self):
        self.items = []

    def add(self, severity, code, scope, message):
        if severity not in SEVERITIES:
            raise ValueError("unknown severity: %r" % (severity,))
        self.items.append({"severity": severity, "code": code, "scope": scope, "message": message})

    def info(self, code, scope, message):
        self.add("info", code, scope, message)

    def warning(self, code, scope, message):
        self.add("warning", code, scope, message)

    def error(self, code, scope, message):
        self.add("error", code, scope, message)

    def blocking(self, code, scope, message):
        self.add("blocking", code, scope, message)

    def count(self, severity):
        return sum(1 for item in self.items if item["severity"] == severity)

    def worst(self):
        worst = -1
        for item in self.items:
            worst = max(worst, SEVERITIES.index(item["severity"]))
        return SEVERITIES[worst] if worst >= 0 else "none"

    def codes(self, scope_prefix=""):
        return [i["code"] for i in self.items if i["scope"].startswith(scope_prefix)]


# --------------------------------------------------------------------------- paths

_UNSAFE = re.compile(r"[^A-Za-z0-9_\-]+")
_SEGMENT = re.compile(r"^[A-Za-z0-9_.\-~]+$")
_TARGET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,63}$")
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}


def is_safe_target(name):
    """True for names usable as a Unity asset / folder name on every platform."""
    return bool(isinstance(name, str) and _TARGET.match(name) and name.upper() not in _RESERVED)


def safe_name(text, max_len=48):
    """Deterministic ASCII name. Lossy conversions get a short hash suffix so that
    two different sources can never collapse into the same name."""
    raw = str(text)
    cleaned = re.sub(r"_+", "_", _UNSAFE.sub("_", raw)).strip("._- ")
    cleaned = cleaned[:max_len].strip("._- ") or "item"
    if cleaned != raw:
        cleaned = "%s_%s" % (cleaned, hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8])
    if not cleaned[0].isalnum():
        cleaned = "x" + cleaned
    if cleaned.split(".")[0].upper() in _RESERVED:
        cleaned = "x_" + cleaned
    return cleaned


def check_rel_path(path):
    """Validate a manifest-relative path. Returns it unchanged or raises BridgeError."""
    if not isinstance(path, str) or not path:
        raise BridgeError("empty relative path")
    if len(path) > 180:
        raise BridgeError("relative path too long: %s" % path)
    if path.startswith("/") or "\\" in path or ":" in path:
        raise BridgeError("path must be relative and use '/': %s" % path)
    for segment in path.split("/"):
        if segment in ("", ".", "..") or not _SEGMENT.match(segment):
            raise BridgeError("unsafe path segment %r in %s" % (segment, path))
        if segment.endswith(".") or segment.split(".")[0].upper() in _RESERVED:
            raise BridgeError("reserved or dot-terminated segment %r in %s" % (segment, path))
    return path


def is_unity_asset_path(path, suffix=""):
    """'Assets/...' path without traversal; optional required suffix (e.g. '.mat')."""
    if not isinstance(path, str) or not path.startswith("Assets/") or "\\" in path:
        return False
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return path.lower().endswith(suffix.lower()) if suffix else True


# --------------------------------------------------------------------------- json / hashing

def round_floats(value, digits=6):
    """Recursively round floats so manifests are byte-stable across platforms."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise BridgeError("non-finite number cannot be written to a manifest")
        rounded = round(value, digits)
        return 0.0 if rounded == 0 else rounded
    if isinstance(value, dict):
        return {str(k): round_floats(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [round_floats(v, digits) for v in value]
    return value


def dump_json(value):
    """Canonical JSON text (sorted keys, UTF-8, trailing newline)."""
    return json.dumps(round_floats(value), ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def pixel_hash(width, height, channels, pixels):
    """Hash of decoded pixels; independent of the zlib build that wrote the PNG."""
    head = struct.pack(">III", width, height, channels)
    return hashlib.sha256(head + bytes(pixels)).hexdigest()


# --------------------------------------------------------------------------- image probing

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
UNITY_FORMATS = ("png", "jpg", "tga", "tif", "exr", "bmp", "psd", "hdr")


def detect_image_format(data, name=""):
    """Format from magic bytes (extension is only trusted for TGA, which has none)."""
    if data[:8] == PNG_SIGNATURE:
        return "png"
    if data[:2] == b"\xff\xd8":
        return "jpg"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tif"
    if data[:4] == b"\x76\x2f\x31\x01":
        return "exr"
    if data[:2] == b"BM":
        return "bmp"
    if data[:4] == b"8BPS":
        return "psd"
    if data[:10] == b"#?RADIANCE" or data[:6] == b"#?RGBE":
        return "hdr"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"DDS ":
        return "dds"
    if "." in name and name.rsplit(".", 1)[1].lower() == "tga":
        return "tga"
    return ""


def png_info(data):
    """Header facts of a PNG, or None. color_type 0/4 means the file is greyscale."""
    if len(data) < 33 or data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        return None
    width, height, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", data[16:29])
    channels = {0: 1, 2: 3, 3: 3, 4: 2, 6: 4}.get(ctype, 0)
    return {"width": width, "height": height, "bit_depth": depth, "color_type": ctype,
            "channels": channels, "interlace": interlace}


def jpeg_info(data):
    """(width, height, channels) from the first SOF marker, or None."""
    if data[:2] != b"\xff\xd8":
        return None
    pos, size = 2, len(data)
    while pos + 9 < size:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if 0xD0 <= marker <= 0xD9 or marker == 0x01:
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
            return {"width": width, "height": height, "bit_depth": data[pos + 4], "channels": data[pos + 9]}
        pos += 2 + length
    return None


def image_dimensions(data):
    """Best-effort header probe: dict(width, height, bit_depth, channels, gray) or None."""
    info = png_info(data)
    if info:
        return {"width": info["width"], "height": info["height"], "bit_depth": info["bit_depth"],
                "channels": info["channels"], "gray": info["color_type"] in (0, 4)}
    info = jpeg_info(data)
    if info:
        return {"width": info["width"], "height": info["height"], "bit_depth": info["bit_depth"],
                "channels": info["channels"], "gray": info["channels"] == 1}
    return None


# --------------------------------------------------------------------------- tiny PNG codec

def _chunk(tag, payload):
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)


def encode_png(width, height, channels, rows_top_down):
    """8-bit PNG (1=grey, 2=grey+alpha, 3=RGB, 4=RGBA). First row is the top row."""
    stride = width * channels
    if len(rows_top_down) != stride * height:
        raise BridgeError("pixel buffer does not match %dx%dx%d" % (width, height, channels))
    ctype = {1: 0, 2: 4, 3: 2, 4: 6}[channels]
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += rows_top_down[y * stride:(y + 1) * stride]
    header = struct.pack(">IIBBBBB", width, height, 8, ctype, 0, 0, 0)
    return PNG_SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _chunk(b"IEND", b"")


def decode_png(data):
    """Decode an 8-bit non-interlaced PNG. Returns (width, height, channels, rows_top_down)."""
    info = png_info(data)
    if not info or info["bit_depth"] != 8 or info["interlace"] or info["color_type"] == 3:
        raise BridgeError("only 8-bit non-interlaced, non-palette PNG is supported by this decoder")
    width, height, channels = info["width"], info["height"], info["channels"]
    pos, idat = 8, bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        if tag == b"IDAT":
            idat += data[pos + 8:pos + 8 + length]
        pos += 12 + length
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    out = bytearray(stride * height)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 255
        elif ftype != 0:
            raise BridgeError("corrupt PNG filter type %d" % ftype)
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return width, height, channels, bytes(out)
