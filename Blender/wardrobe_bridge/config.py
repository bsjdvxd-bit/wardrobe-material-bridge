"""Typed, validated export config and fur profile (plain Python, no bpy).

Every object is read through ``Reader`` which enforces types, ranges, choices
and rejects unknown keys, so a typo never silently changes an export.
"""

from __future__ import annotations

import copy
import json
import math
import os

from . import CONFIG_SCHEMA, CONFIG_VERSION, FUR_PROFILE_SCHEMA, FUR_PROFILE_VERSION
from .core import BridgeError, is_safe_target, is_unity_asset_path

ROLES = ("base_color", "metallic", "roughness", "alpha", "normal", "height")
SHADER_PROFILES = ("standard", "textile_print", "template")
ALPHA_MODES = ("auto", "opaque", "cutout", "coverage", "fade")
COMPRESSION = ("hq", "normal", "none")
UNBAKED_POLICIES = ("report", "accept_single_image")
INK_SOURCES = ("auto", "metallic", "color_distance", "opacity", "full")
CHANNELS = ("RGB", "R", "G", "B", "A", "LUMA")
FUR_STRATEGIES = ("split_submesh", "mask")
LENGTH_MODES = ("explicit_mm", "measured_pile", "parent_length")
MASK_SIZES = (256, 512, 1024, 2048)

_REQ = object()


class Reader:
    def __init__(self, data, where):
        if not isinstance(data, dict):
            raise BridgeError("%s: expected a JSON object" % where)
        self.data, self.where, self.seen = data, where, set()

    def _raw(self, key, default):
        self.seen.add(key)
        value = self.data.get(key)
        if value is None:
            if default is _REQ:
                raise BridgeError("%s: missing required key '%s'" % (self.where, key))
            return _REQ
        return value

    def _fail(self, key, what):
        raise BridgeError("%s.%s: %s" % (self.where, key, what))

    def text(self, key, default=_REQ, choices=None, allow_empty=False):
        value = self._raw(key, default)
        if value is _REQ:
            return default
        if not isinstance(value, str) or (not allow_empty and not value.strip()):
            self._fail(key, "expected a non-empty string")
        if choices and value not in choices:
            self._fail(key, "must be one of %s" % ", ".join(choices))
        return value

    def number(self, key, default=_REQ, lo=None, hi=None, integer=False):
        value = self._raw(key, default)
        if value is _REQ:
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)):
            self._fail(key, "expected a finite number")
        if integer and int(value) != value:
            self._fail(key, "expected an integer")
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            self._fail(key, "out of range [%s, %s]" % (lo, hi))
        return int(value) if integer else float(value)

    def flag(self, key, default=_REQ):
        value = self._raw(key, default)
        if value is _REQ:
            return default
        if not isinstance(value, bool):
            self._fail(key, "expected true or false")
        return value

    def items(self, key, default=_REQ, kind=None):
        value = self._raw(key, default)
        if value is _REQ:
            return list(default)
        if not isinstance(value, list) or (kind and any(not isinstance(v, kind) or isinstance(v, bool) for v in value)):
            self._fail(key, "expected a list")
        return list(value)

    def child(self, key, default=_REQ):
        value = self._raw(key, default)
        if value is _REQ:
            return dict(default)
        if not isinstance(value, dict):
            self._fail(key, "expected an object")
        return value

    def done(self):
        unknown = sorted(k for k in self.data if k not in self.seen and not k.startswith("_"))
        if unknown:
            raise BridgeError("%s: unknown key(s): %s" % (self.where, ", ".join(unknown)))


def _asset(path, where, suffix=".mat"):
    if path and not is_unity_asset_path(path, suffix):
        raise BridgeError("%s: '%s' must be a Unity asset path like Assets/.../x%s" % (where, path, suffix))
    return path


# --------------------------------------------------------------------------- prints

def parse_print(data, where):
    r = Reader(data, where)
    out = {"name": r.text("name"), "atlas": r.text("atlas", "base_color", ROLES)}
    if not is_safe_target(out["name"]):
        raise BridgeError("%s.name: use letters, digits, '_' or '-'" % where)
    pixel, uv = r.child("pixel_rect", {}), r.items("uv_rect", [], (int, float))
    if bool(pixel) == bool(uv):
        raise BridgeError("%s: give exactly one of pixel_rect or uv_rect" % where)
    if pixel:
        p = Reader(pixel, where + ".pixel_rect")
        out["rect"] = {"kind": "pixel", "x": p.number("x", lo=0, integer=True), "y": p.number("y", lo=0, integer=True),
                       "width": p.number("width", lo=1, integer=True), "height": p.number("height", lo=1, integer=True),
                       "origin": p.text("origin", "top_left", ("top_left", "bottom_left"))}
        p.done()
    else:
        if len(uv) != 4 or not (0 <= uv[0] < uv[2] <= 1 and 0 <= uv[1] < uv[3] <= 1):
            raise BridgeError("%s.uv_rect: expected [u_min, v_min, u_max, v_max] inside 0..1" % where)
        out["rect"] = {"kind": "uv", "uv": [float(v) for v in uv]}
    m = Reader(r.child("ink_mask", {}), where + ".ink_mask")
    out["ink"] = {"source": m.text("source", "auto", INK_SOURCES), "low": m.number("low", 0.04, 0, 1),
                  "high": m.number("high", 0.0, 0, 1)}
    m.done()
    s = Reader(r.child("sheen", {}), where + ".sheen")
    strength = s.data.get("strength", "authored")
    s.seen.add("strength")
    if strength != "authored" and (isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 <= strength <= 1):
        raise BridgeError("%s.sheen.strength: use \"authored\" or a number 0..1" % where)
    out["sheen"] = {"mode": "authored" if strength == "authored" else "explicit",
                    "strength": 0.0 if strength == "authored" else float(strength),
                    "tint": s.number("tint", 1.0, 0, 1), "smoothness_scale": s.number("smoothness_scale", 1.0, 0, 2),
                    "smoothness_max": s.number("smoothness_max", 1.0, 0, 1), "diffuse_keep": s.number("diffuse_keep", 0.0, 0, 1)}
    s.done()
    r.done()
    return out


def resolve_print_rect(rect, width, height):
    """Pixel rect (top-left origin, snapped outward to multiples of 4) plus its UV rect."""
    if rect["kind"] == "pixel":
        x0, w, h = rect["x"], rect["width"], rect["height"]
        y0 = rect["y"] if rect["origin"] == "top_left" else height - rect["y"] - h
        x1, y1 = x0 + w, y0 + h
    else:
        u0, v0, u1, v1 = rect["uv"]
        x0, x1 = int(math.floor(u0 * width)), int(math.ceil(u1 * width))
        y0, y1 = int(math.floor((1 - v1) * height)), int(math.ceil((1 - v0) * height))
    x0, y0 = x0 // 4 * 4, y0 // 4 * 4
    x1, y1 = min(width, -(-x1 // 4) * 4), min(height, -(-y1 // 4) * 4)
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
        raise BridgeError("print rect (%d,%d)-(%d,%d) is outside the %dx%d atlas" % (x0, y0, x1, y1, width, height))
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0, "atlas_width": width, "atlas_height": height,
            "u_min": x0 / width, "u_max": x1 / width, "v_min": 1 - y1 / height, "v_max": 1 - y0 / height}


# --------------------------------------------------------------------------- materials

def parse_material(data, where, defaults):
    r = Reader(data, where)
    out = {"source": r.text("source"), "target": r.text("target")}
    if not is_safe_target(out["target"]):
        raise BridgeError("%s.target: '%s' is not a safe asset name (ASCII letters, digits, '_', '-')" % (where, out["target"]))
    out["shader_profile"] = r.text("shader_profile", defaults["shader_profile"], SHADER_PROFILES)
    out["template_material"] = _asset(r.text("template_material", "", allow_empty=True), where + ".template_material")
    if out["shader_profile"] == "template" and not out["template_material"]:
        raise BridgeError("%s: shader_profile 'template' needs template_material" % where)
    out["bindings"] = []
    for i, b in enumerate(r.items("bindings", [], dict)):
        br = Reader(b, "%s.bindings[%d]" % (where, i))
        out["bindings"].append({"role": br.text("role"), "property": br.text("property")})
        br.done()
    out["set_floats"] = []
    for i, b in enumerate(r.items("set_floats", [], dict)):
        br = Reader(b, "%s.set_floats[%d]" % (where, i))
        out["set_floats"].append({"name": br.text("name"), "value": br.number("value")})
        br.done()
    out["keywords"] = r.items("keywords", [], str)
    out["alpha"] = r.text("alpha", defaults["alpha"], ALPHA_MODES)
    out["alpha_cutoff"] = r.number("alpha_cutoff", 0.5, 0, 1)
    sided = r.data.get("double_sided", "auto")
    r.seen.add("double_sided")
    if sided != "auto" and not isinstance(sided, bool):
        raise BridgeError("%s.double_sided: use \"auto\", true or false" % where)
    out["double_sided"] = sided
    out["require"] = r.items("require", [], str)
    for role in out["require"]:
        if role not in ROLES:
            raise BridgeError("%s.require: unknown role '%s'" % (where, role))
    out["unbaked_policy"] = r.text("unbaked_policy", defaults["unbaked_policy"], UNBAKED_POLICIES)
    out["maps"] = {}
    for role, entry in sorted(r.child("maps", {}).items()):
        if role not in ROLES:
            raise BridgeError("%s.maps: unknown role '%s'" % (where, role))
        mr = Reader(entry, "%s.maps.%s" % (where, role))
        item = {"image": mr.text("image", "", allow_empty=True), "file": mr.text("file", "", allow_empty=True),
                "channel": mr.text("channel", "", CHANNELS + ("",), allow_empty=True), "invert": mr.flag("invert", False)}
        mr.done()
        if bool(item["image"]) == bool(item["file"]):
            raise BridgeError("%s.maps.%s: give exactly one of image (datablock name) or file (relative path)" % (where, role))
        if item["file"] and (os.path.isabs(item["file"]) or ".." in item["file"].replace("\\", "/").split("/")):
            raise BridgeError("%s.maps.%s.file: must be relative to an --asset-root, without '..'" % (where, role))
        out["maps"][role] = item
    out["max_size"] = r.number("max_size", 0, 0, 16384, integer=True)
    out["compression"] = r.text("compression", defaults["compression"], COMPRESSION)
    out["aniso_level"] = r.number("aniso_level", defaults["aniso_level"], 1, 16, integer=True)
    out["metallic_scale"] = r.number("metallic_scale", 1.0, 0, 1)
    out["smoothness_scale"] = r.number("smoothness_scale", 1.0, 0, 2)
    out["specular_highlights"] = r.flag("specular_highlights", True)
    out["reflections"] = r.flag("reflections", True)
    out["prints"] = [parse_print(p, "%s.prints[%d]" % (where, i)) for i, p in enumerate(r.items("prints", [], dict))]
    names = [p["name"].lower() for p in out["prints"]]
    if len(set(names)) != len(names):
        raise BridgeError("%s.prints: duplicate print name" % where)
    r.done()
    return out


# --------------------------------------------------------------------------- fur profile

FUR_PROPERTY_DEFAULTS = {
    "main_texture": "_MainTex", "length_vector": "_FurVector", "layers": "_FurLayerNum", "ao": "_FurAO",
    "randomize": "_FurRandomize", "gravity": "_FurGravity", "root_offset": "_FurRootOffset",
    "cutout_length": "_FurCutoutLength", "noise": "_FurNoiseMask", "mask": "_FurMask",
    "length_mask": "_FurLengthMask", "vertex_color_length": "_VertexColor2FurVector",
}


def deep_merge(base, patch):
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def parse_fur_profile(data, where="fur_profile"):
    """Validate a fur profile. ``None`` for an optional number means: keep the template value."""
    r = Reader(data, where)
    if r.text("schema") != FUR_PROFILE_SCHEMA or r.number("schema_version", integer=True) != FUR_PROFILE_VERSION:
        raise BridgeError("%s: expected schema %s version %d" % (where, FUR_PROFILE_SCHEMA, FUR_PROFILE_VERSION))
    out = {"name": r.text("name"), "description": r.text("description", "", allow_empty=True)}
    out["shader_names"] = r.items("shader_names", ["Hidden/lilToonFurTwoPass"], str)
    out["template_material"] = _asset(r.text("template_material", "", allow_empty=True), where + ".template_material")
    out["require_shader"] = r.flag("require_shader", True)
    props = dict(FUR_PROPERTY_DEFAULTS)
    for key, value in r.child("properties", {}).items():
        if key not in props or not isinstance(value, str) or not value:
            raise BridgeError("%s.properties: unknown or empty entry '%s'" % (where, key))
        props[key] = value
    out["properties"] = props
    out["max_length_mm"] = r.number("max_length_mm", 20.0, 0.1, 200)
    lr = Reader(r.child("length"), where + ".length")
    length = {"mode": lr.text("mode", choices=LENGTH_MODES), "value_mm": lr.number("value_mm", 0.0, 0),
              "scale": lr.number("scale", 1.0, 0.001, 100), "min_mm": lr.number("min_mm", 0.5, 0),
              "max_mm": lr.number("max_mm", out["max_length_mm"], 0), "fallback_mm": lr.number("fallback_mm", 0.0, 0)}
    lr.done()
    if length["mode"] == "explicit_mm" and not 0 < length["value_mm"] <= out["max_length_mm"]:
        raise BridgeError("%s.length.value_mm: explicit length must be within (0, %g] mm (short pile scope)" % (where, out["max_length_mm"]))
    if length["mode"] != "explicit_mm" and not 0 < length["fallback_mm"] <= out["max_length_mm"]:
        raise BridgeError("%s.length.fallback_mm: required (0, %g] mm for mode %s" % (where, out["max_length_mm"], length["mode"]))
    if length["min_mm"] > length["max_mm"] or length["max_mm"] > out["max_length_mm"]:
        raise BridgeError("%s.length: need min_mm <= max_mm <= max_length_mm" % where)
    out["length"] = length
    out["length_unit_scale"] = r.number("length_unit_scale", 1.0, 0.0001, 10000)
    out["layers"] = r.number("layers", None, 1, 64, integer=True)
    out["ao"] = r.number("ao", None, 0, 1)
    out["randomize"] = r.number("randomize", None, 0, 1)
    out["gravity"] = r.number("gravity", None, 0, 1)
    out["root_offset"] = r.number("root_offset", None, -1, 0)
    out["cutout_length"] = r.number("cutout_length", None, 0, 10)
    out["noise_tiling"] = r.number("noise_tiling", None, 0.01, 1000)
    out["vertex_color_length"] = r.flag("vertex_color_length", None)
    out["noise_texture"] = r.text("noise_texture", "", allow_empty=True)
    out["rebind_main_texture"] = r.flag("rebind_main_texture", True)
    gr = Reader(r.child("region", {}), where + ".region")
    out["region"] = {"strategy": gr.text("strategy", "split_submesh", FUR_STRATEGIES),
                     "face_threshold": gr.number("face_threshold", 0.5, 0.01, 1),
                     "mask_resolution": gr.number("mask_resolution", 1024, integer=True),
                     "seam_padding_px": gr.number("seam_padding_px", 2, 0, 16, integer=True),
                     "bind_fur_mask": gr.flag("bind_fur_mask", False), "bind_length_mask": gr.flag("bind_length_mask", False),
                     "max_mismatch_ratio": gr.number("max_mismatch_ratio", 0.02, 0, 1)}
    gr.done()
    if out["region"]["mask_resolution"] not in MASK_SIZES:
        raise BridgeError("%s.region.mask_resolution: one of %s" % (where, MASK_SIZES))
    out["range_policy"] = r.text("range_policy", "warn", ("warn", "clamp", "error"))
    r.done()
    return out


def parse_fur(data, where, base_dir):
    r = Reader(data, where)
    profile_path = r.text("profile")
    full = profile_path if os.path.isabs(profile_path) else os.path.join(base_dir, profile_path)
    if not os.path.isfile(full):
        raise BridgeError("%s.profile: file not found: %s" % (where, profile_path))
    with open(full, "r", encoding="utf-8-sig") as handle:
        raw_profile = json.load(handle)
    overrides = r.child("overrides", {})
    out = {"profile_file": os.path.basename(full), "raw_profile": raw_profile, "overrides": overrides,
           "required": r.flag("required", True), "objects": r.items("objects", [], str),
           "export_affected_materials": r.flag("export_affected_materials", True),
           "expect_parts": r.items("expect_parts", [], str), "parts": []}
    out["profile"] = parse_fur_profile(deep_merge(raw_profile, overrides), where + ".profile+overrides")
    for i, part in enumerate(r.items("parts", [], dict)):
        pw = "%s.parts[%d]" % (where, i)
        pr = Reader(part, pw)
        name = pr.text("name")
        if not is_safe_target(name):
            raise BridgeError("%s.name: not a safe asset name" % pw)
        mr = Reader(pr.child("match", {}), pw + ".match")
        match = {"material": mr.text("material", "", allow_empty=True), "object": mr.text("object", "", allow_empty=True),
                 "udim": mr.number("udim", 0, 0, 9999, integer=True)}
        mr.done()
        part_overrides = pr.child("overrides", {})
        item = {"name": name, "match": match, "overrides": part_overrides,
                "template_material": _asset(pr.text("template_material", "", allow_empty=True), pw + ".template_material"),
                "regions": pr.items("regions", [], str), "unity_slot_names": pr.items("unity_slot_names", [], str),
                "profile": parse_fur_profile(deep_merge(deep_merge(raw_profile, overrides), part_overrides), pw + ".profile+overrides")}
        pr.done()
        out["parts"].append(item)
    names = [p["name"].lower() for p in out["parts"]]
    if len(set(names)) != len(names):
        raise BridgeError("%s.parts: duplicate part name" % where)
    r.done()
    return out


# --------------------------------------------------------------------------- top level

def parse_config(data, base_dir="."):
    r = Reader(data, "config")
    if r.text("schema") != CONFIG_SCHEMA or r.number("schema_version", integer=True) != CONFIG_VERSION:
        raise BridgeError("config: expected schema %s version %d" % (CONFIG_SCHEMA, CONFIG_VERSION))
    out = {"export_name": r.text("export_name"), "render_target": r.text("render_target", "EEVEE", ("EEVEE", "CYCLES", "ALL"))}
    if not is_safe_target(out["export_name"]):
        raise BridgeError("config.export_name: not a safe folder name")
    dr = Reader(r.child("defaults", {}), "config.defaults")
    defaults = {"shader_profile": dr.text("shader_profile", "standard", SHADER_PROFILES),
                "alpha": dr.text("alpha", "auto", ALPHA_MODES), "compression": dr.text("compression", "hq", COMPRESSION),
                "aniso_level": dr.number("aniso_level", 8, 1, 16, integer=True),
                "unbaked_policy": dr.text("unbaked_policy", "report", UNBAKED_POLICIES)}
    dr.done()
    out["defaults"] = defaults
    out["materials"] = [parse_material(m, "config.materials[%d]" % i, defaults) for i, m in enumerate(r.items("materials", [], dict))]
    targets = [m["target"].lower() for m in out["materials"]]
    if len(set(targets)) != len(targets):
        raise BridgeError("config.materials: duplicate target name (case-insensitive)")
    fur = r.child("fur", {})
    out["fur"] = parse_fur(fur, "config.fur", base_dir) if fur else None
    if not out["materials"] and not out["fur"]:
        raise BridgeError("config: nothing to export (no materials and no fur section)")
    r.done()
    return out


def load_config(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    return parse_config(data, os.path.dirname(os.path.abspath(path)))


def auto_material(source, target, defaults):
    """Config entry for a fur-affected material that was not listed explicitly."""
    return parse_material({"source": source, "target": target}, "auto:" + target, defaults)
