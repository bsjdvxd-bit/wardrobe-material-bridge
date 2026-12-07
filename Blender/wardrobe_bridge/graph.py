"""bpy-free analysis of a single-Principled material graph.

Works on duck-typed nodes (``type``, ``name``, ``inputs``, ``outputs``, socket
``links`` / ``default_value``), so unit tests can feed fake graphs. The rule is
strict: a socket is only bound to an image when the path from the image to the
socket is an identity, a channel pick, or a 1-D remap that is captured exactly
as a 256-entry LUT. Anything else is reported as *unbaked*, with the nodes that
would still have to be baked listed by name.
"""

from __future__ import annotations

LUMA = (0.2126, 0.7152, 0.0722)
SEPARATE_TYPES = ("SEPARATE_COLOR", "SEPRGB", "SEPARATE_RGB")
EXTRA_INPUTS = (  # (socket names, neutral value, label)
    (("Sheen Weight", "Sheen"), 0.0, "sheen"), (("Subsurface Weight", "Subsurface"), 0.0, "subsurface"),
    (("Transmission Weight", "Transmission"), 0.0, "transmission"), (("Coat Weight", "Clearcoat"), 0.0, "coat"),
    (("Anisotropic",), 0.0, "anisotropic"), (("Emission Strength",), 0.0, "emission"),
)


class Unbaked(Exception):
    pass


def new_slot(role):
    return {"role": role, "kind": "none", "image": None, "image_name": "", "channel": "", "constant": [],
            "lut": [], "uv_map": "", "extension": "REPEAT", "origin": "graph", "approximate": False,
            "strength": 1.0, "bump_distance": 0.0, "usage": "", "missing": [], "candidates": [], "texture": ""}


def find_socket(sockets, names):
    for name in names:
        for sock in sockets:
            if getattr(sock, "identifier", None) == name or getattr(sock, "name", None) == name:
                return sock
    return None


def source_of(socket):
    """(node, output socket) feeding an input, skipping reroutes; None when unlinked."""
    for _ in range(64):
        if socket is None:
            return None
        link = next((l for l in (getattr(socket, "links", None) or ()) if not getattr(l, "is_muted", False)), None)
        if link is None:
            return None
        if getattr(link.from_node, "type", "") != "REROUTE":
            return link.from_node, link.from_socket
        socket = link.from_node.inputs[0]
    return None


def describe(node):
    extra = ["%s=%s" % (k, getattr(node, k)) for k in ("blend_type", "operation", "space") if getattr(node, k, None)]
    label = getattr(node, "label", "") or getattr(node, "name", "")
    return "%s%s '%s'" % (node.type, "[" + ",".join(extra) + "]" if extra else "", label)


def upstream(socket):
    """Breadth-first walk. Returns (non-image nodes, [(image node, output name)])."""
    nodes, images, seen, queue = [], [], set(), [socket]
    while queue and len(seen) < 256:
        src = source_of(queue.pop(0))
        if src is None:
            continue
        node, out = src
        key = (node.name, getattr(out, "name", "") if node.type == "TEX_IMAGE" else "")
        if key in seen:
            continue
        seen.add(key)
        if node.type == "TEX_IMAGE":
            images.append((node, getattr(out, "name", "Color")))
        else:
            nodes.append(node)
            queue.extend(node.inputs)
    return nodes, images


def _scalar(value):
    try:
        return float(value)
    except TypeError:
        return float(sum(value[i] * LUMA[i] for i in range(3)))


def _compose(inner, outer):
    return outer if inner is None else (lambda x: outer(inner(x)))


def _scalar_chain(node, out, depth=0):
    """Return (image node, channel, fn or None). ``fn`` maps the 0..1 channel value."""
    if depth > 12:
        raise Unbaked("chain too deep")
    kind = node.type
    if kind == "TEX_IMAGE":
        return node, ("A" if getattr(out, "name", "") == "Alpha" else "LUMA"), None
    if kind in SEPARATE_TYPES:
        if kind == "SEPARATE_COLOR" and getattr(node, "mode", "RGB") != "RGB":
            raise Unbaked(describe(node) + " is not in RGB mode")
        index = next((i for i, s in enumerate(node.outputs) if s is out or getattr(s, "identifier", 1) == getattr(out, "identifier", 2)), -1)
        src = source_of(node.inputs[0])
        if index not in (0, 1, 2) or not src or src[0].type != "TEX_IMAGE" or getattr(src[1], "name", "") == "Alpha":
            raise Unbaked(describe(node) + " is not fed directly by an image colour")
        return src[0], "RGB"[index], None
    if kind == "RGBTOBW":
        src = source_of(node.inputs[0])
        if not src:
            raise Unbaked(describe(node) + " has no input")
        return _scalar_chain(src[0], src[1], depth + 1)
    if kind == "MATH" and node.operation == "MAXIMUM":
        left, right = node.inputs[0], node.inputs[1]
        first, second = source_of(left), source_of(right)
        if bool(first) == bool(second):
            raise Unbaked(describe(node) + " needs one image branch and one constant")
        src = first or second
        floor = _scalar((right if first else left).default_value)
        image, channel, inner = _scalar_chain(src[0], src[1], depth + 1)
        def maximum(value):
            result = max(value, floor)
            return min(1.0, max(0.0, result)) if node.use_clamp else result
        return image, channel, _compose(inner, maximum)
    if kind == "INVERT":
        fac, col = find_socket(node.inputs, ("Fac", "Factor")), find_socket(node.inputs, ("Color",))
        src = source_of(col)
        if source_of(fac) is not None or not src:
            raise Unbaked(describe(node) + " has a driven factor or no colour input")
        f = _scalar(fac.default_value)
        image, channel, inner = _scalar_chain(src[0], src[1], depth + 1)
        return image, channel, _compose(inner, lambda x: x + f * (1.0 - 2.0 * x))
    if kind == "VALTORGB":
        src = source_of(node.inputs[0])
        if not src:
            raise Unbaked(describe(node) + " has no factor input")
        image, channel, inner = _scalar_chain(src[0], src[1], depth + 1)
        ramp, use_alpha = node.color_ramp, getattr(out, "name", "") == "Alpha"

        def evaluate(x):
            rgba = ramp.evaluate(min(1.0, max(0.0, x)))
            return float(rgba[3]) if use_alpha else float(sum(rgba[i] * LUMA[i] for i in range(3)))
        return image, channel, _compose(inner, evaluate)
    raise Unbaked(describe(node))


def _trace_uv(node, slot, issues, scope):
    slot["extension"] = getattr(node, "extension", "REPEAT")
    if getattr(node, "projection", "FLAT") != "FLAT":
        issues.warning("projection_unsupported", scope, "%s: image node uses %s projection; only FLAT UV mapping transfers." % (slot["role"], node.projection))
    src = source_of(find_socket(node.inputs, ("Vector",)))
    while src is not None:
        vec, out = src
        if vec.type == "UVMAP":
            slot["uv_map"] = getattr(vec, "uv_map", "") or ""
            return
        if vec.type == "TEX_COORD" and getattr(out, "name", "") == "UV":
            return
        if vec.type == "MAPPING":
            issues.warning("uv_transform", scope, "%s: Mapping node '%s' transforms the UVs; the transform is NOT transferred." % (slot["role"], vec.name))
            src = source_of(find_socket(vec.inputs, ("Vector",)))
            continue
        issues.warning("uv_unsupported", scope, "%s: texture coordinates come from %s; only mesh UV maps transfer." % (slot["role"], describe(vec)))
        return


def _bind_image(slot, node, channel, issues, scope):
    image = getattr(node, "image", None)
    if image is None:
        issues.error("image_missing", scope, "%s: image texture node '%s' has no image." % (slot["role"], node.name))
        return
    slot.update(kind="image", image=image, image_name=image.name, channel=channel)
    _trace_uv(node, slot, issues, scope)


def _unbaked(slot, socket, reason, policy, scalar, issues, scope):
    nodes, images = upstream(socket)
    slot["kind"] = "unbaked"
    slot["missing"] = [describe(n) for n in nodes]
    names = []
    for node, _out in images:
        if getattr(node, "image", None) is not None and node.image.name not in names:
            names.append(node.image.name)
    slot["candidates"] = names
    missing = "; ".join(slot["missing"]) or reason
    if policy == "accept_single_image" and len(names) == 1:
        node, out_name = next((n, o) for n, o in images if getattr(n, "image", None) is not None)
        channel = "A" if out_name == "Alpha" else ("LUMA" if scalar else "RGB")
        _bind_image(slot, node, channel, issues, scope)
        slot["approximate"] = True
        issues.warning("unbaked_accepted", scope, "%s: image '%s' is bound IN PLACE OF an unbaked node chain (declared policy accept_single_image). Not equivalent; still missing: %s." % (slot["role"], names[0], missing))
    else:
        issues.warning("unbaked_chain", scope, "%s: node chain is not an image and was NOT bound. Still missing (bake needed): %s. Candidate images: %s. Bake it and declare it under 'maps', or set unbaked_policy to accept_single_image." % (slot["role"], missing, ", ".join(names) or "none"))


def trace_scalar(role, socket, issues, scope, policy="report", invert=False):
    slot = new_slot(role)
    if socket is None:
        return slot
    src = source_of(socket)
    if src is None:
        value = _scalar(socket.default_value)
        slot.update(kind="constant", constant=[1.0 - value if invert else value])
        return slot
    try:
        node, channel, fn = _scalar_chain(src[0], src[1])
    except Unbaked as exc:
        _unbaked(slot, socket, str(exc), policy, True, issues, scope)
        return slot
    _bind_image(slot, node, channel, issues, scope)
    if invert:
        fn = _compose(fn, lambda x: 1.0 - x)
    if fn is not None and slot["kind"] == "image":
        slot["lut"] = [min(1.0, max(0.0, fn(i / 255.0))) for i in range(256)]
    return slot


def trace_color(role, socket, issues, scope, policy="report"):
    slot = new_slot(role)
    if socket is None:
        return slot
    src = source_of(socket)
    if src is None:
        slot.update(kind="constant", constant=[float(v) for v in socket.default_value][:4])
    elif src[0].type == "TEX_IMAGE" and getattr(src[1], "name", "") != "Alpha":
        _bind_image(slot, src[0], "RGB", issues, scope)
    else:
        _unbaked(slot, socket, describe(src[0]), policy, False, issues, scope)
    return slot


def trace_normal(socket, issues, scope, policy="report"):
    """Returns (normal slot, height slot). Normal Map wins; Bump/Height is reported, never merged."""
    normal, height = new_slot("normal"), new_slot("height")
    src = source_of(socket) if socket is not None else None
    if src is None:
        return normal, height
    node = src[0]
    if node.type == "BUMP":
        height = trace_scalar("height", find_socket(node.inputs, ("Height",)), issues, scope, policy)
        height["usage"] = "bump"
        strength, distance = find_socket(node.inputs, ("Strength",)), find_socket(node.inputs, ("Distance",))
        height["strength"] = _scalar(strength.default_value) if strength is not None and source_of(strength) is None else 1.0
        height["bump_distance"] = _scalar(distance.default_value) if distance is not None and source_of(distance) is None else 0.0
        inner = find_socket(node.inputs, ("Normal",))
        if source_of(inner) is not None:
            normal, _ = trace_normal(inner, issues, scope, policy)
            issues.warning("bump_over_normal_unbaked", scope, "normal: Blender perturbs the Normal Map with Bump '%s' (height). The Normal Map takes precedence in Unity; the height/bump contribution is NOT baked into it." % node.name)
        else:
            issues.warning("bump_only", scope, "normal: only Bump '%s' (height) drives the normal. No tangent normal map exists; bake height to a normal map to transfer it." % node.name)
        return normal, height
    if node.type == "NORMAL_MAP":
        if getattr(node, "space", "TANGENT") != "TANGENT":
            issues.warning("normal_space", scope, "normal: Normal Map '%s' uses %s space; only TANGENT transfers." % (node.name, node.space))
            return normal, height
        strength = find_socket(node.inputs, ("Strength",))
        if strength is not None and source_of(strength) is None:
            normal["strength"] = _scalar(strength.default_value)
        elif strength is not None:
            issues.warning("normal_strength_driven", scope, "normal: Normal Map strength is driven by nodes; 1.0 is used.")
        color = source_of(find_socket(node.inputs, ("Color",)))
        if color and color[0].type == "TEX_IMAGE":
            strength_value = normal["strength"]
            _bind_image(normal, color[0], "RGB", issues, scope)
            normal["strength"] = strength_value
            if getattr(node, "uv_map", "") and not normal["uv_map"]:
                normal["uv_map"] = node.uv_map
        else:
            _unbaked(normal, find_socket(node.inputs, ("Color",)), "normal colour is not an image", "report", False, issues, scope)
        return normal, height
    _unbaked(normal, socket, describe(node), "report", False, issues, scope)
    return normal, height


def analyze_material(output_node, issues, scope, policy="report"):
    """Analyse the graph behind a Material Output node. Returns dict(status, slots{role: slot})."""
    result = {"status": "unsupported", "slots": {}, "principled": ""}
    surface = find_socket(output_node.inputs, ("Surface",)) if output_node is not None else None
    src = source_of(surface)
    if src is None:
        issues.error("no_surface", scope, "Material Output has no surface shader; nothing can be read from the graph.")
        return result
    node, bsdf, mix_alpha = src[0], None, None
    if node.type == "BSDF_PRINCIPLED":
        bsdf = node
    elif node.type == "MIX_SHADER":
        first, second = source_of(node.inputs[1]), source_of(node.inputs[2])
        kinds = (first[0].type if first else "", second[0].type if second else "")
        if kinds == ("BSDF_TRANSPARENT", "BSDF_PRINCIPLED"):
            bsdf, mix_alpha = second[0], (node.inputs[0], False)
        elif kinds == ("BSDF_PRINCIPLED", "BSDF_TRANSPARENT"):
            bsdf, mix_alpha = first[0], (node.inputs[0], True)
    if bsdf is None:
        nodes, _images = upstream(surface)
        issues.error("unsupported_surface", scope, "Surface is not a single Principled BSDF (found: %s). Declare every map under 'maps' to export this material." % "; ".join(describe(n) for n in nodes[:8]))
        return result
    result["principled"] = bsdf.name
    ins = bsdf.inputs
    slots = result["slots"]
    slots["base_color"] = trace_color("base_color", find_socket(ins, ("Base Color",)), issues, scope, policy)
    slots["metallic"] = trace_scalar("metallic", find_socket(ins, ("Metallic",)), issues, scope, policy)
    slots["roughness"] = trace_scalar("roughness", find_socket(ins, ("Roughness",)), issues, scope, policy)
    alpha_socket = find_socket(ins, ("Alpha",))
    if mix_alpha is not None:
        if alpha_socket is not None and (source_of(alpha_socket) is not None or _scalar(alpha_socket.default_value) < 0.999):
            issues.warning("alpha_double", scope, "alpha: both a Transparent mix and the Principled Alpha are used; only the mix factor is transferred.")
        slots["alpha"] = trace_scalar("alpha", mix_alpha[0], issues, scope, policy, invert=mix_alpha[1])
    else:
        slots["alpha"] = trace_scalar("alpha", alpha_socket, issues, scope, policy)
    slots["normal"], slots["height"] = trace_normal(find_socket(ins, ("Normal",)), issues, scope, policy)
    displacement = find_socket(output_node.inputs, ("Displacement",))
    if source_of(displacement) is not None:
        nodes, images = upstream(displacement)
        names = sorted({n.image.name for n, _ in images if getattr(n, "image", None) is not None})
        issues.warning("displacement_ignored", scope, "height: Material Output displacement (%s; images: %s) is NOT transferred." % ("; ".join(describe(n) for n in nodes) or "direct", ", ".join(names) or "none"))
        if slots["height"]["kind"] == "none" and len(images) == 1 and getattr(images[0][0], "image", None) is not None:
            _bind_image(slots["height"], images[0][0], "LUMA", issues, scope)
            slots["height"]["usage"] = "displacement"
    for names, neutral, label in EXTRA_INPUTS:
        sock = find_socket(ins, names)
        if sock is None:
            continue
        if source_of(sock) is not None or abs(_scalar(sock.default_value) - neutral) > 1e-4:
            issues.warning("principled_input_ignored", scope, "Principled '%s' (%s) is used in Blender and has no equivalent in the Unity target; it is NOT transferred." % (sock.name, label))
    uv_maps = sorted({s["uv_map"] for s in slots.values() if s["kind"] == "image"})
    if len(uv_maps) > 1:
        issues.warning("multiple_uv", scope, "Images use several UV maps (%s). Unity main maps share one UV set; slots not on the base colour UV map will be misplaced." % ", ".join(u or "<active render UV>" for u in uv_maps))
    incomplete = any(s["kind"] == "unbaked" or s["approximate"] for s in slots.values())
    result["status"] = "incomplete" if incomplete else "ok"
    return result
