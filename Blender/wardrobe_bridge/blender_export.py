"""Blender side of Wardrobe Bridge (requires bpy; run through export_wardrobe.py).

Never saves the .blend and never calls unpack/save on source images: packed images
are written from ``packed_file.data`` and external ones are copied byte-for-byte.
"""

from __future__ import annotations

import os

import bpy

from . import MANIFEST_FILE, MANIFEST_SCHEMA, MANIFEST_VERSION, TOOL_VERSION, graph
from .config import ROLES, auto_material, resolve_print_rect
from .core import (UNITY_FORMATS, BridgeError, Issues, check_rel_path, detect_image_format, dump_json,
                   image_dimensions, safe_name, sha256_hex)

SCALAR_ROLES = ("metallic", "roughness", "alpha", "height")
DEFAULT_CHANNEL = {"base_color": "RGB", "normal": "RGB"}


def output_node(material, target):
    tree = material.node_tree
    if tree is None:
        return None
    for kind in (target, "ALL", "EEVEE", "CYCLES"):
        try:
            node = tree.get_output_node(kind)
        except Exception:
            node = None
        if node is not None:
            return node
    return next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)


def read_image_bytes(image):
    """Original file bytes of an image datablock: (data, 'packed' | 'external')."""
    if image.source != "FILE":
        raise BridgeError("image '%s' has source %s; only single FILE images are exported (UDIM/sequence/generated images must be saved or split first)" % (image.name, image.source))
    if image.packed_file is not None:
        return bytes(image.packed_file.data), "packed"
    path = bpy.path.abspath(image.filepath_raw or image.filepath, library=image.library)
    if not os.path.isfile(path):
        raise BridgeError("image '%s': external file is missing" % image.name)
    with open(path, "rb") as handle:
        return handle.read(), "external"


def image_is_data(image):
    settings = image.colorspace_settings
    return bool(getattr(settings, "is_data", settings.name in ("Non-Color", "Raw")))


class Exporter:
    def __init__(self, config, out_dir, asset_roots=()):
        self.config = config
        self.out_dir = os.path.abspath(out_dir)
        self.asset_roots = [os.path.abspath(p) for p in asset_roots]
        if bpy.data.filepath:
            self.asset_roots.append(os.path.dirname(bpy.data.filepath))
        self.issues = Issues()
        self.textures = {}
        self.materials = []
        self.by_source = {}
        self.temp_images = []

    # ------------------------------------------------------------------ files
    def add_texture(self, rel, data, intent, width, height, extra=None):
        """Write one file below the export folder (only when changed) and register it."""
        check_rel_path(rel)
        if rel.lower() in (p.lower() for p in self.textures):
            raise BridgeError("texture path collision: %s" % rel)
        full = os.path.join(self.out_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        same = False
        if os.path.isfile(full) and os.path.getsize(full) == len(data):
            with open(full, "rb") as handle:
                same = handle.read() == data
        if not same:
            with open(full, "wb") as handle:
                handle.write(data)
        entry = {"path": rel, "sha256": sha256_hex(data), "hash_kind": "file", "bytes": len(data), "width": int(width),
                 "height": int(height), "bit_depth": 8, "channels": 0, "format": rel.rsplit(".", 1)[1], "intent": intent,
                 "source_name": "", "source_kind": "derived", "source_colorspace": "", "max_size": 0,
                 "compression": "hq", "aniso_level": 8, "wrap": "repeat", "unity_import": True}
        entry.update(extra or {})
        self.textures[rel] = entry
        return rel

    def add_derived(self, rel, array_u8, intent, extra=None):
        from . import derive
        data, digest = derive.png_bytes(array_u8)
        meta = {"sha256": digest, "hash_kind": "pixels", "channels": 1 if array_u8.ndim == 2 else array_u8.shape[2]}
        meta.update(extra or {})
        return self.add_texture(rel, data, intent, array_u8.shape[1], array_u8.shape[0], meta)

    def find_asset_file(self, rel):
        for root in self.asset_roots:
            full = os.path.join(root, *rel.replace("\\", "/").split("/"))
            if os.path.isfile(full):
                return full
        return ""

    # ------------------------------------------------------------------ materials
    def _declared_slot(self, role, decl, scope):
        slot = graph.new_slot(role)
        slot["origin"] = "declared"
        if decl["image"]:
            image = bpy.data.images.get(decl["image"])
            if image is None:
                self.issues.error("declared_image_missing", scope, "%s: declared image datablock '%s' does not exist." % (role, decl["image"]))
                return slot
        else:
            full = self.find_asset_file(decl["file"])
            if not full:
                self.issues.error("declared_file_missing", scope, "%s: declared file '%s' was not found under any --asset-root." % (role, decl["file"]))
                return slot
            image = bpy.data.images.load(full, check_existing=False)
            if role != "base_color":
                image.colorspace_settings.name = "Non-Color"
            self.temp_images.append(image)
        slot.update(kind="image", image=image, image_name=os.path.basename(decl["file"]) if decl["file"] else image.name,
                    channel=decl["channel"] or DEFAULT_CHANNEL.get(role, "LUMA"))
        if decl["invert"]:
            slot["lut"] = [1.0 - i / 255.0 for i in range(256)]
        return slot

    def _export_source(self, target, role, slot, spec, scope):
        image = slot["image"]
        try:
            data, kind = read_image_bytes(image)
        except BridgeError as exc:
            self.issues.error("image_unreadable", scope, "%s: %s" % (role, exc))
            slot["kind"] = "none"
            return
        fmt = detect_image_format(data, image.filepath or image.name)
        if fmt not in UNITY_FORMATS:
            self.issues.error("image_format", scope, "%s: image '%s' is %s, which Unity cannot import." % (role, slot["image_name"], fmt or "an unknown format"))
            slot["kind"] = "none"
            return
        dims = image_dimensions(data) or {"width": int(image.size[0]), "height": int(image.size[1]),
                                          "bit_depth": 0, "channels": int(image.channels), "gray": False}
        if dims["width"] <= 0 or dims["height"] <= 0:
            self.issues.error("image_size", scope, "%s: image '%s' has no readable dimensions." % (role, slot["image_name"]))
            slot["kind"] = "none"
            return
        is_data = image_is_data(image)
        intent = "normal_tangent" if role == "normal" else ("data_linear" if role != "base_color" or is_data else "color_srgb")
        if role in SCALAR_ROLES and not is_data:
            self.issues.warning("scalar_not_data", scope, "%s: image '%s' is tagged %s in Blender, so the render reads it colour-managed. The exporter uses the stored values; tag it Non-Color to remove the ambiguity." % (role, slot["image_name"], image.colorspace_settings.name))
        if role == "base_color" and is_data:
            self.issues.warning("color_tagged_data", scope, "base_color: image '%s' is tagged Non-Color; it is imported as linear colour." % slot["image_name"])
        if slot["channel"] == "LUMA" and dims.get("gray"):
            slot["channel"] = "R"
        bound = role in ("base_color", "normal") or any(b["role"] == role for b in spec["bindings"])
        clamp = slot["extension"] in ("EXTEND", "CLIP")
        if slot["extension"] == "CLIP":
            self.issues.warning("extension_clip", scope, "%s: image extension CLIP is approximated by clamping." % role)
        slot["texture"] = self.add_texture(
            "textures/%s/%s.%s" % (target, role, fmt), data, intent, dims["width"], dims["height"],
            {"bit_depth": dims["bit_depth"], "channels": dims["channels"], "source_name": slot["image_name"],
             "source_kind": "declared_file" if image in self.temp_images else kind,
             "source_colorspace": image.colorspace_settings.name, "max_size": spec["max_size"],
             "compression": spec["compression"], "aniso_level": spec["aniso_level"],
             "wrap": "clamp" if clamp else "repeat", "unity_import": bound})
        slot["width"], slot["height"] = dims["width"], dims["height"]

    def _plane(self, slot):
        """Scalar plane of an image slot (channel pick + LUT), or None."""
        from . import derive
        if slot["kind"] != "image" or not slot["texture"]:
            return None
        return derive.apply_lut(derive.pick(derive.load_pixels(slot["image"]), slot["channel"] or "LUMA"), slot["lut"])

    def _scalar_value(self, slot, default, scope):
        if slot["kind"] == "constant":
            return float(slot["constant"][0])
        if slot["kind"] != "image":
            self.issues.warning("slot_default", scope, "%s: no usable source (%s); default %.2f is used." % (slot["role"], slot["kind"], default))
        return default

    def _export_prints(self, spec, slots, entry, scope):
        """Ink coverage masks from decoded pixels; returns [(rect, coverage, sheen)] for baking."""
        from . import derive
        inks = []
        for pr in spec["prints"]:
            pscope = "%s/print:%s" % (scope, pr["name"])
            atlas = slots[pr["atlas"]]
            if atlas["kind"] != "image" or not atlas["texture"]:
                self.issues.error("print_atlas_missing", pscope, "atlas role '%s' has no exported image; the print cannot be located." % pr["atlas"])
                continue
            try:
                rect = resolve_print_rect(pr["rect"], atlas["width"], atlas["height"])
            except BridgeError as exc:
                self.issues.error("print_rect", pscope, str(exc))
                continue
            source = pr["ink"]["source"]
            coverage = None
            if source in ("auto", "metallic", "opacity"):
                role = "alpha" if source == "opacity" else "metallic"
                plane = self._plane(slots[role])
                if plane is not None:
                    r0, r1, c0, c1 = derive.rect_slices(rect, plane.shape[0], plane.shape[1])
                    coverage = derive.ink_from_scalar(plane[r0:r1, c0:c1], pr["ink"]["low"], pr["ink"]["high"])
                    if source == "auto" and float(coverage.max()) <= 0.0:
                        coverage = None
                elif source != "auto":
                    self.issues.error("ink_source_missing", pscope, "ink mask source '%s' needs an image on the %s slot." % (source, role))
                    continue
                del plane
            if coverage is None and source in ("auto", "color_distance"):
                pixels = derive.load_pixels(atlas["image"])
                r0, r1, c0, c1 = derive.rect_slices(rect, pixels.shape[0], pixels.shape[1])
                coverage = derive.ink_from_color(pixels[r0:r1, c0:c1], pr["ink"]["low"], pr["ink"]["high"])
                source = "color_distance"
                del pixels
            elif coverage is None:
                import numpy as np
                coverage = np.ones((rect["height"], rect["width"]), np.float32)
            elif source == "auto":
                source = "metallic"
            ratio = float(coverage.mean())
            if ratio <= 0.0:
                self.issues.error("ink_empty", pscope, "ink mask is empty inside the declared region; check the rect or ink_mask settings.")
            mask_rel = self.add_derived("textures/%s/ink_%s.png" % (spec["target"], pr["name"]), derive.to_bytes(coverage),
                                        "data_linear", {"source_name": "ink mask (%s)" % source, "wrap": "clamp",
                                                        "compression": spec["compression"], "aniso_level": spec["aniso_level"]})
            item = dict(rect)
            item.update(name=pr["name"], atlas_role=pr["atlas"], ink_mask=mask_rel, ink_source=source, ink_coverage=ratio,
                        sheen_mode=pr["sheen"]["mode"], sheen_strength=pr["sheen"]["strength"], sheen_tint=pr["sheen"]["tint"],
                        ink_smoothness_scale=pr["sheen"]["smoothness_scale"], ink_smoothness_max=pr["sheen"]["smoothness_max"],
                        ink_diffuse_keep=pr["sheen"]["diffuse_keep"], baked=spec["shader_profile"] != "textile_print")
            entry["prints"].append(item)
            inks.append((rect, coverage, pr["sheen"]))
            if spec["max_size"] and spec["max_size"] < max(atlas["width"], atlas["height"]):
                self.issues.warning("print_reduced", pscope, "max_size %d is below the %dx%d atlas: the print loses definition by explicit request." % (spec["max_size"], atlas["width"], atlas["height"]))
            if spec["shader_profile"] == "standard" and (pr["sheen"]["tint"] != 1.0 or pr["sheen"]["diffuse_keep"] != 0.0):
                self.issues.warning("sheen_needs_textile", pscope, "sheen tint / diffuse_keep only work with shader_profile textile_print; the Standard profile bakes ink metallic and smoothness only.")
        return inks

    def export_material(self, spec):
        from . import derive
        target, scope = spec["target"], "material:" + spec["target"]
        material = bpy.data.materials.get(spec["source"])
        if material is None:
            self.issues.error("material_missing", scope, "Blender material '%s' does not exist (names must match exactly)." % spec["source"])
            return None
        node = output_node(material, self.config["render_target"])
        analysis = graph.analyze_material(node, self.issues, scope, spec["unbaked_policy"])
        slots = {role: analysis["slots"].get(role) or graph.new_slot(role) for role in ROLES}
        for role, decl in spec["maps"].items():
            slots[role] = self._declared_slot(role, decl, scope)
        for role in ROLES:
            if slots[role]["kind"] == "image":
                self._export_source(target, role, slots[role], spec, scope)
        for role in spec["require"]:
            if slots[role]["kind"] not in ("image", "constant") or slots[role]["approximate"]:
                self.issues.error("required_role", scope, "%s is required by the config but is %s." % (role, "approximate" if slots[role]["approximate"] else slots[role]["kind"]))

        base, alpha = slots["base_color"], slots["alpha"]
        factor = [1.0, 1.0, 1.0, 1.0]
        if base["kind"] == "constant":
            factor = (list(base["constant"]) + [1.0] * 4)[:3] + [1.0]
        entry = {"source": spec["source"], "target": target, "graph_status": analysis["status"],
                 "shader_profile": spec["shader_profile"], "template_material": spec["template_material"],
                 "bindings": spec["bindings"], "set_floats": spec["set_floats"], "keywords": spec["keywords"],
                 "alpha_mode": "opaque", "alpha_cutoff": spec["alpha_cutoff"], "double_sided": False,
                 "base_color": base["texture"], "base_color_factor": factor, "normal": slots["normal"]["texture"],
                 "normal_strength": slots["normal"]["strength"], "metallic_smoothness": "", "metallic_factor": 0.0,
                 "smoothness_factor": 0.5, "opacity": "", "specular_highlights": spec["specular_highlights"],
                 "reflections": spec["reflections"], "prints": [], "slots": []}
        sided = spec["double_sided"]
        entry["double_sided"] = (not material.use_backface_culling) if sided == "auto" else bool(sided)
        if entry["double_sided"] and spec["shader_profile"] == "standard":
            self.issues.warning("double_sided_standard", scope, "The source renders double-sided but Unity Standard culls back faces; use shader_profile textile_print for double-sided cloth.")

        inks = self._export_prints(spec, slots, entry, scope) if spec["prints"] else []
        metal, rough = slots["metallic"], slots["roughness"]
        extra = {"max_size": spec["max_size"], "compression": spec["compression"], "aniso_level": spec["aniso_level"]}
        if metal["texture"] or rough["texture"] or inks:
            ref = rough if rough["texture"] else (metal if metal["texture"] else slots[spec["prints"][0]["atlas"]])
            metal_plane = self._plane(metal)
            rough_plane = self._plane(rough)
            packed = derive.pack_metallic_smoothness(
                metal_plane if metal_plane is not None else self._scalar_value(metal, 0.0, scope),
                rough_plane if rough_plane is not None else self._scalar_value(rough, 0.5, scope),
                (ref["height"], ref["width"]), spec["metallic_scale"], spec["smoothness_scale"],
                inks if spec["shader_profile"] != "textile_print" else ())
            del metal_plane, rough_plane
            entry["metallic_smoothness"] = self.add_derived(
                "textures/%s/metallic_smoothness.png" % target, packed, "data_linear",
                dict(extra, source_name="R=metallic(%s) A=1-roughness(%s)" % (metal["image_name"] or "const", rough["image_name"] or "const")))
            entry["metallic_factor"], entry["smoothness_factor"] = 1.0, 1.0
            del packed
        else:
            entry["metallic_factor"] = self._scalar_value(metal, 0.0, scope) * spec["metallic_scale"]
            entry["smoothness_factor"] = (1.0 - self._scalar_value(rough, 0.5, scope)) * spec["smoothness_scale"]

        mode = spec["alpha"]
        if mode == "auto":
            mode = "opaque"
            if alpha["kind"] == "image" or (alpha["kind"] == "constant" and alpha["constant"][0] < 0.999):
                self.issues.warning("alpha_not_declared", scope, "An opacity source exists (%s) but alpha is 'auto', so the material is exported opaque. Declare alpha: cutout, coverage or fade to use it." % (alpha["image_name"] or "constant %.2f" % alpha["constant"][0]))
        if mode != "opaque":
            if alpha["kind"] == "constant":
                entry["base_color_factor"][3] = float(alpha["constant"][0])
            elif alpha["kind"] != "image" or not alpha["texture"]:
                self.issues.error("alpha_missing", scope, "alpha mode '%s' was declared but no opacity source is usable (%s)." % (mode, alpha["kind"]))
                mode = "opaque"
            elif alpha["image"] == base["image"] and alpha["channel"] == "A" and not alpha["lut"]:
                pass  # coverage already lives in the base colour alpha channel
            elif spec["shader_profile"] == "standard":
                pixels = derive.load_pixels(base["image"]) if base["texture"] else None
                plane = self._plane(alpha)
                import numpy as np
                rgba = np.empty(plane.shape + (4,), np.uint8)
                if pixels is None:
                    rgba[:, :, :3] = 255
                else:
                    rgb = pixels[:, :, :3] if pixels.shape[2] >= 3 else np.repeat(pixels[:, :, :1], 3, axis=2)
                    if base["image"].is_float and not image_is_data(base["image"]):
                        rgb = derive.linear_to_srgb(rgb)
                    for i in range(3):
                        rgba[:, :, i] = derive.to_bytes(derive.resize_nearest(rgb[:, :, i], plane.shape[0], plane.shape[1]))
                rgba[:, :, 3] = derive.to_bytes(plane)
                entry["base_color"] = self.add_derived("textures/%s/base_color_alpha.png" % target, rgba, "color_srgb",
                                                       dict(extra, source_name="RGB=%s A=%s" % (base["image_name"], alpha["image_name"])))
                if base["texture"]:
                    self.textures[base["texture"]]["unity_import"] = False
                self.issues.warning("derived_albedo_8bit", scope, "Standard needs coverage in the albedo alpha, so base colour was re-encoded to 8-bit RGBA from decoded pixels (source bytes are kept but unused). Use shader_profile textile_print to keep the original file bound.")
                del pixels, plane, rgba
            else:
                entry["opacity"] = self.add_derived("textures/%s/opacity.png" % target, derive.to_bytes(self._plane(alpha)),
                                                    "data_linear", dict(extra, source_name="opacity from %s" % alpha["image_name"]))
        entry["alpha_mode"] = mode

        for role in ROLES:
            slot = dict(slots[role])
            slot.pop("image", None)
            entry["slots"].append(slot)
        self.materials.append(entry)
        self.by_source.setdefault(spec["source"], []).append(entry)
        return entry

    def ensure_material(self, source):
        """Material entry for a fur-affected Blender material (auto-mapped when not configured)."""
        if source in self.by_source:
            return self.by_source[source][0]
        target = safe_name(source)
        used = {m["target"].lower() for m in self.materials}
        if target.lower() in used:
            target = safe_name(source + "#auto")
        return self.export_material(auto_material(source, target, self.config["defaults"]))

    # ------------------------------------------------------------------ run
    def run(self):
        for spec in self.config["materials"]:
            self.export_material(spec)
        fur = {"required": False, "status": "absent", "parts": [], "systems": []}
        if self.config["fur"] is not None:
            from . import fur_blender
            fur = fur_blender.export_fur(self, self.config["fur"])
        for image in self.temp_images:
            bpy.data.images.remove(image)
        worst = self.issues.worst()
        status = {"blocking": "blocked", "error": "errors", "warning": "warnings"}.get(worst, "ok")
        manifest = {"schema": MANIFEST_SCHEMA, "schema_version": MANIFEST_VERSION, "tool_version": TOOL_VERSION,
                    "export_name": self.config["export_name"], "source_blend": os.path.basename(bpy.data.filepath),
                    "blender_version": bpy.app.version_string, "status": status,
                    "textures": [self.textures[k] for k in sorted(self.textures)], "materials": self.materials,
                    "fur": fur, "issues": self.issues.items}
        os.makedirs(self.out_dir, exist_ok=True)
        with open(os.path.join(self.out_dir, MANIFEST_FILE), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(dump_json(manifest))
        return manifest


def inspect_scene():
    """Read-only dump used to write a config for an unknown .blend."""
    materials = []
    for material in sorted(bpy.data.materials, key=lambda m: m.name):
        nodes = [] if material.node_tree is None else [
            {"type": n.type, "name": n.name, "label": n.label, "image": getattr(getattr(n, "image", None), "name", "")}
            for n in material.node_tree.nodes]
        materials.append({"name": material.name, "safe_target": safe_name(material.name), "users": material.users,
                          "backface_culling": material.use_backface_culling, "nodes": nodes})
    images = [{"name": i.name, "size": [int(i.size[0]), int(i.size[1])], "source": i.source, "packed": i.packed_file is not None,
               "colorspace": i.colorspace_settings.name, "depth": i.depth, "is_float": i.is_float, "channels": i.channels}
              for i in sorted(bpy.data.images, key=lambda i: i.name)]
    objects = []
    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        if obj.type != "MESH":
            continue
        objects.append({"name": obj.name, "scale": [float(v) for v in obj.scale],
                        "materials": [s.material.name if s.material else "" for s in obj.material_slots],
                        "uv_maps": [l.name for l in obj.data.uv_layers], "vertex_groups": [g.name for g in obj.vertex_groups],
                        "shape_keys": 0 if obj.data.shape_keys is None else len(obj.data.shape_keys.key_blocks),
                        "particle_systems": [{"name": p.name, "settings": p.settings.name, "type": p.settings.type,
                                              "density_group": p.vertex_group_density, "hair_length": p.settings.hair_length,
                                              "child_type": p.settings.child_type, "material_slot": p.settings.material}
                                             for p in obj.particle_systems]})
    units = bpy.context.scene.unit_settings
    return {"blend": os.path.basename(bpy.data.filepath), "blender_version": bpy.app.version_string,
            "unit_scale_length": units.scale_length, "unit_system": units.system,
            "materials": materials, "images": images, "mesh_objects": objects}


def print_issues(issues):
    for item in issues:
        print("[wardrobe-bridge] %-8s %-28s %s :: %s" % (item["severity"].upper(), item["code"], item["scope"], item["message"]))


def exit_code(manifest):
    return {"blocked": 2, "errors": 1}.get(manifest["status"], 0)
