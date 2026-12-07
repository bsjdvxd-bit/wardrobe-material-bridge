"""Blender side of the fur transfer (requires bpy).

Supported scope: HAIR particle systems on mesh emitters, optionally limited by a density
vertex group, converted to short shell fur. Long grooms are out of scope and blocked by
the profile's max_length_mm. The density group is turned into per-material UV masks so
Unity can restrict fur to exactly those faces; fur is never widened to a whole slot.
"""

from __future__ import annotations

import os

import bpy

from . import fur, raster
from .core import BridgeError, detect_image_format, encode_png, image_dimensions, pixel_hash, safe_name

SETTING_ATTRS = (
    "type", "emit_from", "count", "hair_length", "hair_step", "use_advanced_hair", "use_modifier_stack", "distribution",
    "normal_factor", "tangent_factor", "object_factor", "factor_random", "length_random",
    "child_type", "child_percent", "child_nbr", "rendered_child_count", "child_length", "child_length_threshold",
    "child_radius", "child_roundness", "virtual_parents", "clump_factor", "clump_shape",
    "roughness_1", "roughness_1_size", "roughness_2", "roughness_2_size", "roughness_2_threshold",
    "roughness_endpoint", "roughness_end_shape", "kink", "kink_amplitude", "kink_frequency",
    "radius_scale", "root_radius", "tip_radius", "shape", "render_type", "display_step", "render_step", "material", "material_slot",
)


def _plain(value):
    if isinstance(value, (bool, int, float, str)):
        return value
    try:
        return [float(v) for v in value]
    except TypeError:
        return str(value)


def find_hair_systems(object_names, issues, block):
    objects = []
    if object_names:
        for name in object_names:
            obj = bpy.data.objects.get(name)
            if obj is None or obj.type != "MESH":
                block("fur_object_missing", "fur", "Configured emitter object '%s' is not a mesh in this file." % name)
            else:
                objects.append(obj)
    else:
        objects = sorted((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: o.name)
    found = []
    for obj in objects:
        for index, psys in enumerate(obj.particle_systems):
            if psys.settings is not None and psys.settings.type == "HAIR":
                found.append((obj, index, psys))
            else:
                issues.info("fur_not_hair", "fur:%s/%s" % (obj.name, psys.name), "Particle system is not HAIR and is ignored.")
    return found


def measure_strands(obj, index, unit_scale, limit=300):
    """Best-effort strand measurement from the evaluated viewport path cache (world space)."""
    try:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        obj_eval = obj.evaluated_get(depsgraph)
        psys = obj_eval.particle_systems[index]
        steps = 1 << int(psys.settings.display_step)
        parents, children = len(psys.particles), len(psys.child_particles)

        def reach(number):
            root = psys.co_hair(obj_eval, particle_no=number, step=0)
            best = 0.0
            for step in range(1, steps + 1):
                point = psys.co_hair(obj_eval, particle_no=number, step=step)
                if point.x == 0.0 and point.y == 0.0 and point.z == 0.0:
                    break
                best = max(best, (point - root).length)
            return best * unit_scale * 1000.0

        def sample(first, count):
            if count <= 0:
                return []
            stride = max(1, count // limit)
            return sorted(r for r in (reach(first + i) for i in range(0, count, stride)) if r > 0.0)

        parent_reach, child_reach = sample(0, parents), sample(parents, children)
        basis = child_reach or parent_reach
        if not basis:
            return {"method": "co_hair", "error": "no strand points in the path cache"}

        def pct(values, q):
            return values[min(len(values) - 1, int(q * len(values)))] if values else 0.0
        return {"method": "co_hair viewport path cache, max distance from root", "parents_sampled": len(parent_reach),
                "children_sampled": len(child_reach), "parent_reach_p50_mm": pct(parent_reach, 0.5),
                "pile_p50_mm": pct(basis, 0.5), "pile_p90_mm": pct(basis, 0.9), "pile_max_mm": basis[-1]}
    except Exception as exc:  # measurement is advisory; detection must not fail because of it
        return {"method": "co_hair", "error": str(exc)}


def describe_system(obj, index, psys):
    settings = psys.settings
    units = bpy.context.scene.unit_settings
    scale = [float(v) for v in obj.matrix_world.to_scale()]
    slot = int(settings.material) - 1
    hair_material = obj.material_slots[slot].material if 0 <= slot < len(obj.material_slots) else None
    modifier = next((m for m in obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == psys), None)
    record = {"object": obj.name, "system": psys.name, "settings_name": settings.name,
              "settings": {name: _plain(getattr(settings, name)) for name in SETTING_ATTRS if getattr(settings, name, None) is not None},
              "density_group": psys.vertex_group_density, "density_invert": bool(psys.invert_vertex_group_density),
              "length_group": psys.vertex_group_length, "is_edited": bool(getattr(psys, "is_edited", False)),
              "hair_material_slot": int(settings.material), "hair_material": hair_material.name if hair_material else "",
              "show_viewport": bool(modifier.show_viewport) if modifier else True, "show_render": bool(modifier.show_render) if modifier else True,
              "object_scale": scale, "unit_scale_length": float(units.scale_length), "unit_system": units.system,
              "length_unit": getattr(units, "length_unit", ""),
              "parent_length_mm": fur.parent_length_mm(settings.hair_length, units.scale_length, scale)}
    record["measured"] = measure_strands(obj, index, float(units.scale_length))
    return record


def mesh_triangles(obj, group_name, invert):
    """Triangle records per material slot from the unmodified mesh datablock (read-only)."""
    mesh = obj.data
    uv_layer = next((layer for layer in mesh.uv_layers if layer.active_render), None) or mesh.uv_layers.active
    if uv_layer is None:
        raise BridgeError("emitter '%s' has no UV map; a density mask cannot be transported" % obj.name)
    uv_index = list(mesh.uv_layers).index(uv_layer)
    mesh.calc_loop_triangles()
    uvs = [0.0] * (len(mesh.loops) * 2)
    try:
        uv_layer.uv.foreach_get("vector", uvs)
    except Exception:
        uv_layer.data.foreach_get("uv", uvs)
    if group_name:
        group = obj.vertex_groups.get(group_name)
        if group is None:
            raise BridgeError("density vertex group '%s' does not exist on '%s'" % (group_name, obj.name))
        weights = [0.0] * len(mesh.vertices)
        for vertex in mesh.vertices:
            for element in vertex.groups:
                if element.group == group.index:
                    weights[vertex.index] = element.weight
                    break
        if invert:
            weights = [1.0 - w for w in weights]
    else:
        weights = [1.0] * len(mesh.vertices)
    count = len(mesh.loop_triangles)
    loops, verts = [0] * (count * 3), [0] * (count * 3)
    slots, areas = [0] * count, [0.0] * count
    mesh.loop_triangles.foreach_get("loops", loops)
    mesh.loop_triangles.foreach_get("vertices", verts)
    mesh.loop_triangles.foreach_get("material_index", slots)
    mesh.loop_triangles.foreach_get("area", areas)
    per_slot = {}
    for t in range(count):
        l0, l1, l2 = loops[3 * t], loops[3 * t + 1], loops[3 * t + 2]
        v0, v1, v2 = verts[3 * t], verts[3 * t + 1], verts[3 * t + 2]
        per_slot.setdefault(slots[t], []).append((
            (uvs[2 * l0], uvs[2 * l0 + 1]), (uvs[2 * l1], uvs[2 * l1 + 1]), (uvs[2 * l2], uvs[2 * l2 + 1]),
            weights[v0], weights[v1], weights[v2], areas[t], v0, v1, v2))
    return per_slot, uv_layer.name, uv_index


def export_fur(ex, cfg):
    """Detect hair, rasterise density masks and resolve one fur part per affected material slot."""
    issues = ex.issues
    block = issues.blocking if cfg["required"] else issues.warning
    out = {"required": cfg["required"], "status": "absent", "profile": cfg["profile"]["name"], "parts": [], "systems": []}
    systems = find_hair_systems(cfg["objects"], issues, block)
    if not systems:
        block("fur_absent", "fur", "No HAIR particle system was found%s. The fur path is required and is NOT replaced by flat cloth." % (" on the configured objects" if cfg["objects"] else ""))
    taken, used = set(), set()
    for obj, index, psys in systems:
        scope = "fur:%s/%s" % (obj.name, psys.name)
        record = describe_system(obj, index, psys)
        out["systems"].append(record)
        settings = record["settings"]
        if settings.get("emit_from") != "FACE":
            issues.warning("fur_emit_from", scope, "Hair is emitted from %s; only FACE emission maps cleanly to shell fur." % settings.get("emit_from"))
        if record["is_edited"]:
            issues.warning("fur_edited", scope, "Hair was edited (combed) in particle edit mode; grooming direction is NOT transferred.")
        if record["length_group"]:
            issues.warning("fur_length_group", scope, "Length vertex group '%s' is NOT transferred (only the density group is)." % record["length_group"])
        if "error" in record["measured"]:
            issues.info("fur_not_measured", scope, "Strand measurement unavailable (%s); length modes that need it use the fallback." % record["measured"]["error"])
        group = record["density_group"]
        if not group:
            issues.warning("fur_no_density_group", scope, "No density vertex group: the whole emitter grows hair, so every material slot of '%s' is treated as fur." % obj.name)
        try:
            per_slot, uv_name, uv_index = mesh_triangles(obj, group, record["density_invert"])
        except BridgeError as exc:
            block("fur_mesh", scope, str(exc))
            continue
        record["uv_map"] = uv_name
        for slot_index in sorted(per_slot):
            triangles = per_slot[slot_index]
            tiles = raster.fur_tiles(triangles)
            if not tiles:
                continue
            material = obj.material_slots[slot_index].material if slot_index < len(obj.material_slots) else None
            material_name = material.name if material else ""
            candidate = {"material": material_name, "object": obj.name, "udims": [raster.udim_number(t) for t in tiles]}
            spec = fur.match_part(cfg["parts"], candidate, used)
            profile = spec["profile"] if spec else cfg["profile"]
            region = profile["region"]
            threshold = raster.weight_byte(region["face_threshold"])
            result = raster.build_masks(triangles, region["mask_resolution"], threshold, region["seam_padding_px"])
            stats = result["stats"]
            if stats["fur_triangles"] == 0:
                issues.info("fur_slot_below_threshold", scope, "Material slot %d ('%s') only has density weights below the face threshold; no fur part." % (slot_index, material_name))
                continue
            if spec:
                used.add(spec["name"])
            name = fur.unique_name(spec["name"] if spec else safe_name(material_name or "%s_slot%d" % (obj.name, slot_index)), taken)
            pscope = "fur:" + name
            if slot_index == record["hair_material_slot"] - 1:
                issues.info("fur_on_hair_slot", pscope, "The emitting faces use the hair render material slot itself.")
            mixed = stats["coverage_ratio"] < 0.999
            strategy = region["strategy"] if mixed else "whole_slot"
            if mixed:
                issues.warning("fur_mixed_material", pscope, "Density group '%s' covers %.1f%% of material '%s' (slot %d). Strategy '%s' keeps fur on those faces only; the fur material must never be assigned to the whole slot." % (group, stats["coverage_ratio"] * 100.0, material_name, slot_index, strategy))
            if stats["mismatch_ratio"] > region["max_mismatch_ratio"]:
                issues.error("fur_mask_mismatch", pscope, "Replaying Unity's UV-centroid classification on the source mesh disagrees with the density group on %.1f%% of the fur area (false fur %.1f%%, missed %.1f%%). Raise region.mask_resolution or separate overlapping UVs." % (stats["mismatch_ratio"] * 100.0, stats["false_fur_ratio"] * 100.0, stats["missed_fur_ratio"] * 100.0))
            length_mm, length_source, note = fur.resolve_length(profile, record)
            if note:
                issues.warning("fur_length", pscope, note)
            if length_mm > profile["max_length_mm"]:
                block("fur_too_long", pscope, "Resolved length %.2f mm exceeds the short-pile limit %.2f mm." % (length_mm, profile["max_length_mm"]))
                continue

            bind_masks = strategy == "mask" or region["bind_fur_mask"] or region["bind_length_mask"]
            masks = []
            for tile in sorted(result["masks"]):
                mask = result["masks"][tile]
                rows = mask.rows_top_down()
                udim = raster.udim_number(tile)
                rel = "fur/%s_mask_%s.png" % (name, udim if udim else "t%d_%d" % tile)
                ex.add_texture(rel, encode_png(mask.size, mask.size, 1, rows), "data_linear", mask.size, mask.size,
                               {"sha256": pixel_hash(mask.size, mask.size, 1, rows), "hash_kind": "pixels", "channels": 1,
                                "source_name": "density group '%s' of %s" % (group, obj.name), "compression": "none",
                                "unity_import": bind_masks})
                masks.append({"tile_u": tile[0], "tile_v": tile[1], "udim": udim, "texture": rel, "width": mask.size, "height": mask.size})

            cloth = None
            if material is not None:
                cloth = ex.ensure_material(material_name) if cfg["export_affected_materials"] else (ex.by_source.get(material_name) or [None])[0]
            props = profile["properties"]
            textures = []
            if profile["rebind_main_texture"]:
                if cloth is not None and cloth["base_color"]:
                    textures.append({"property": props["main_texture"], "texture": cloth["base_color"], "role": "main"})
                else:
                    issues.info("fur_main_texture_kept", pscope, "No exported base colour for '%s'; the fur material keeps the template's main texture." % material_name)
            if bind_masks:
                if len(masks) == 1:
                    if strategy == "mask" or region["bind_fur_mask"]:
                        textures.append({"property": props["mask"], "texture": masks[0]["texture"], "role": "mask"})
                    if strategy == "mask" or region["bind_length_mask"]:
                        textures.append({"property": props["length_mask"], "texture": masks[0]["texture"], "role": "length_mask"})
                else:
                    block("fur_mask_tiles", pscope, "Fur of this slot spans %d UV tiles; one material can bind one mask. Use strategy split_submesh." % len(masks))
            if profile["noise_texture"]:
                full = ex.find_asset_file(profile["noise_texture"])
                if not full:
                    issues.error("fur_noise_missing", pscope, "noise_texture '%s' was not found under any --asset-root." % profile["noise_texture"])
                else:
                    with open(full, "rb") as handle:
                        data = handle.read()
                    dims, fmt = image_dimensions(data), detect_image_format(data, full)
                    if dims is None or not fmt:
                        issues.error("fur_noise_format", pscope, "noise_texture must be PNG or JPEG.")
                    else:
                        rel = ex.add_texture("fur/%s_noise.%s" % (name, fmt), data, "data_linear", dims["width"], dims["height"],
                                             {"source_name": os.path.basename(full), "source_kind": "declared_file", "bit_depth": dims["bit_depth"]})
                        textures.append({"property": props["noise"], "texture": rel, "role": "noise"})

            match_names = [n for n in [material_name, cloth["target"] if cloth else ""] + (spec["unity_slot_names"] if spec else []) if n]
            out["parts"].append({
                "name": name, "target_material": "Fur_" + name, "object": obj.name, "system": psys.name,
                "source_material": material_name, "source_slot": slot_index, "cloth_target": cloth["target"] if cloth else "",
                "match_names": match_names, "regions": spec["regions"] if spec else [], "strategy": strategy, "mixed": mixed,
                "coverage_ratio": stats["coverage_ratio"], "mismatch_ratio": stats["mismatch_ratio"],
                "fur_triangles": stats["fur_triangles"], "triangles": stats["triangles"], "threshold_byte": threshold,
                "uv_map": uv_name, "uv_index": uv_index, "masks": masks, "islands": result["islands"][:32],
                "template_material": (spec["template_material"] if spec else "") or profile["template_material"],
                "shader_names": profile["shader_names"], "require_shader": profile["require_shader"],
                "length_mm": length_mm, "length_source": length_source, "range_policy": profile["range_policy"],
                "ops": fur.build_ops(profile, length_mm), "textures": textures})
            issues.info("fur_part", pscope, "%d of %d triangles, %.1f%% of the slot area, %d island(s), length %.2f mm (%s)." % (
                stats["fur_triangles"], stats["triangles"], stats["coverage_ratio"] * 100.0, len(result["islands"]), length_mm, length_source))

    names = {p["name"].lower() for p in out["parts"]}
    for expected in cfg["expect_parts"]:
        if expected.lower() not in names:
            block("fur_part_missing", "fur:" + expected, "Expected fur part '%s' was not produced (no furred faces matched it). Run 'inspect' and check the part's match fields." % expected)
    if systems and not out["parts"]:
        block("fur_no_region", "fur", "Hair systems exist but no furred faces were resolved into a part.")
    out["status"] = "blocked" if issues.count("blocking") else ("ok" if out["parts"] else "absent")
    return out
