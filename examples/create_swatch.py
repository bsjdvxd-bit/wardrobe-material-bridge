"""Create a small original Blender fixture. Run from Blender with -- <output.blend>."""
import sys
from pathlib import Path

import bpy


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    if output.exists():
        raise FileExistsError(output)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add()
    swatch = bpy.context.object
    swatch.name = "Cotton swatch"
    material = bpy.data.materials.new("Striped cotton")
    material.use_nodes = True
    swatch.data.materials.append(material)
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.68
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = bpy.data.images.load(str(Path(__file__).with_name("stripes.png")))
    texture.image.pack()
    tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(output))


if __name__ == "__main__":
    main()
