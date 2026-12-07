"""Fur profile resolution (pure Python): detected hair facts + validated profile -> the
concrete, generic operations the Unity side applies to a fur material."""

from __future__ import annotations


def parent_length_mm(hair_length, unit_scale, object_scale):
    """World length of a freshly grown parent strand. This is NOT the visible pile depth:
    children, roughness and kink decide that, so it is never copied 1:1 to Unity."""
    return float(hair_length) * float(unit_scale) * max(abs(float(s)) for s in object_scale) * 1000.0


def resolve_length(profile, record):
    """Returns (length_mm, provenance text, warning text or '')."""
    spec = profile["length"]
    mode = spec["mode"]
    if mode == "explicit_mm":
        return spec["value_mm"], "explicit_mm", ""
    if mode == "measured_pile":
        basis, label = float((record.get("measured") or {}).get("pile_p90_mm", 0.0) or 0.0), "measured pile p90"
    else:
        basis, label = float(record.get("parent_length_mm", 0.0) or 0.0), "parent strand length"
    if basis <= 0.0:
        return spec["fallback_mm"], "fallback_mm", "no %s available; fallback %.2f mm is used." % (label, spec["fallback_mm"])
    value = min(spec["max_mm"], max(spec["min_mm"], basis * spec["scale"]))
    note = "" if value == basis * spec["scale"] else "%s %.3f mm x %.3g was clamped to %.2f mm." % (label, basis, spec["scale"], value)
    return value, "%s %.3f mm x %.3g" % (label, basis, spec["scale"]), note


def build_ops(profile, length_mm):
    """Property operations for the fur material. Only values the profile sets are touched,
    so everything else (passes, keywords, colours, UV ST) stays as in the template."""
    props = profile["properties"]
    ops = [{"kind": "vector_w", "property": props["length_vector"], "value": length_mm * 0.001 * profile["length_unit_scale"], "value2": 0.0}]
    for key in ("layers", "ao", "randomize", "gravity", "root_offset", "cutout_length"):
        if profile[key] is not None:
            ops.append({"kind": "float", "property": props[key], "value": float(profile[key]), "value2": 0.0})
    if profile["noise_tiling"] is not None:
        ops.append({"kind": "tex_scale", "property": props["noise"], "value": profile["noise_tiling"], "value2": profile["noise_tiling"]})
    if profile["vertex_color_length"] is not None:
        ops.append({"kind": "float", "property": props["vertex_color_length"], "value": 1.0 if profile["vertex_color_length"] else 0.0, "value2": 0.0})
    return ops


def match_part(parts, candidate, used):
    """First unused config part whose non-empty match fields all agree with the candidate
    (dict: material, object, udims). Returns the part or None."""
    for part in parts:
        match = part["match"]
        if part["name"] in used:
            continue
        if match["material"] and match["material"] != candidate["material"]:
            continue
        if match["object"] and match["object"] != candidate["object"]:
            continue
        if match["udim"] and match["udim"] not in candidate["udims"]:
            continue
        return part
    return None


def unique_name(name, taken):
    candidate, index = name, 2
    while candidate.lower() in taken:
        candidate = "%s_%d" % (name, index)
        index += 1
    taken.add(candidate.lower())
    return candidate
