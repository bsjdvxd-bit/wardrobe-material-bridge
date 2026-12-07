"""Derived 8-bit maps computed from decoded pixels (numpy; arrays are bottom-up like Blender).

Source images are never re-encoded here: only *derived* maps (metallic/smoothness
pack, ink mask, opacity) are written. Arrays have shape (height, width[, channels]),
row 0 is the bottom row, values are 0..1 floats.
"""

from __future__ import annotations

import numpy as np

from .core import BridgeError, encode_png, pixel_hash


def load_pixels(image):
    """Decoded pixels of a Blender image as float32 (h, w, c). Read-only access."""
    width, height, channels = int(image.size[0]), int(image.size[1]), int(image.channels)
    if width <= 0 or height <= 0 or channels <= 0:
        raise BridgeError("image '%s' has no pixel data (missing or unreadable file)" % image.name)
    buf = np.empty(width * height * channels, dtype=np.float32)
    image.pixels.foreach_get(buf)
    return buf.reshape(height, width, channels)


def pick(pixels, channel):
    """One scalar plane from decoded pixels: R, G, B, A or LUMA."""
    count = pixels.shape[2]
    if channel == "A":
        return pixels[:, :, 3] if count >= 4 else np.ones(pixels.shape[:2], np.float32)
    if channel in ("R", "G", "B"):
        return pixels[:, :, min("RGB".index(channel), count - 1)]
    if count >= 3:
        return pixels[:, :, 0] * 0.2126 + pixels[:, :, 1] * 0.7152 + pixels[:, :, 2] * 0.0722
    return pixels[:, :, 0]


def apply_lut(values, lut):
    if not lut:
        return values
    return np.interp(values, np.linspace(0.0, 1.0, 256), np.asarray(lut, np.float32)).astype(np.float32)


def linear_to_srgb(values):
    values = np.clip(values, 0.0, 1.0)
    return np.where(values <= 0.0031308, values * 12.92, 1.055 * np.power(values, 1.0 / 2.4) - 0.055)


def resize_nearest(plane, height, width):
    if plane.shape[0] == height and plane.shape[1] == width:
        return plane
    rows = np.arange(height) * plane.shape[0] // height
    cols = np.arange(width) * plane.shape[1] // width
    return plane[rows][:, cols]


def rect_slices(rect, height, width):
    """Array slices (row0, row1, col0, col1) of a top-left-origin atlas pixel rect in an
    array of another resolution (same UV layout)."""
    sx, sy = width / float(rect["atlas_width"]), height / float(rect["atlas_height"])
    col0, col1 = int(round(rect["x"] * sx)), int(round((rect["x"] + rect["width"]) * sx))
    top, bottom = int(round(rect["y"] * sy)), int(round((rect["y"] + rect["height"]) * sy))
    return height - bottom, height - top, col0, col1


def _normalize(values, low, high):
    top = high if high > low else float(values.max()) if values.size else 0.0
    if top <= low + 1e-6:
        return np.zeros(values.shape, np.float32)
    return np.clip((values - low) / (top - low), 0.0, 1.0).astype(np.float32)


def ink_from_scalar(region, low, high):
    """Ink coverage from a scalar plane (metallic or opacity): 0 at <= low, 1 at >= high
    (high == 0 means: the maximum found inside the region)."""
    return _normalize(region, low, high)


def ink_from_color(region_rgb, low, high):
    """Ink coverage from colour distance to the cloth colour (median of the region border)."""
    rgb = region_rgb[:, :, :3]
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]], axis=0)
    reference = np.median(border, axis=0)
    distance = np.abs(rgb - reference).max(axis=2)
    return _normalize(distance, low, high)


def pack_metallic_smoothness(metallic, roughness, shape, metallic_scale=1.0, smoothness_scale=1.0, inks=()):
    """RGBA uint8 (bottom-up): RGB = metallic, A = smoothness = 1 - roughness.

    ``metallic`` / ``roughness`` are planes or plain floats. ``inks`` is a list of
    (rect, coverage plane, sheen dict); inside each rect the ink texels get their own
    metallic (explicit sheen strength) and smoothness (scale + cap), independent of the cloth.
    """
    height, width = shape

    def plane(value):
        if isinstance(value, (int, float)):
            return np.full((height, width), float(value), np.float32)
        return resize_nearest(value, height, width).astype(np.float32, copy=True)

    metal = plane(metallic) * metallic_scale
    smooth = (1.0 - plane(roughness)) * smoothness_scale
    for rect, coverage, sheen in inks:
        r0, r1, c0, c1 = rect_slices(rect, height, width)
        if r1 <= r0 or c1 <= c0:
            continue
        k = resize_nearest(coverage, r1 - r0, c1 - c0)
        m, s = metal[r0:r1, c0:c1], smooth[r0:r1, c0:c1]
        if sheen["mode"] == "explicit":
            m += k * (sheen["strength"] - m)
        s += k * (np.minimum(s * sheen["smoothness_scale"], sheen["smoothness_max"]) - s)
    out = np.empty((height, width, 4), np.uint8)
    metal8 = to_bytes(metal)
    out[:, :, 0] = metal8
    out[:, :, 1] = metal8
    out[:, :, 2] = metal8
    out[:, :, 3] = to_bytes(smooth)
    return out


def to_bytes(plane):
    return (np.clip(plane, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def png_bytes(array_u8):
    """PNG file bytes + pixel hash for a bottom-up uint8 array (h, w) or (h, w, c)."""
    if array_u8.ndim == 2:
        array_u8 = array_u8[:, :, None]
    height, width, channels = array_u8.shape
    rows = np.ascontiguousarray(array_u8[::-1]).tobytes()
    return encode_png(width, height, channels, rows), pixel_hash(width, height, channels, rows)
