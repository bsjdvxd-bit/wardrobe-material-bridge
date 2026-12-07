"""Wardrobe Bridge: Blender -> Unity (Built-in RP, PC VRChat) clothing material handoff.

The package is split so that everything except ``blender_io`` runs in plain
Python (no ``bpy``): configuration, node-graph analysis, mask rasterising,
fur profile resolution and manifest assembly are all testable offline.
"""

TOOL_VERSION = "1.0.0"

MANIFEST_SCHEMA = "wardrobe_bridge.manifest"
MANIFEST_VERSION = 1
MANIFEST_FILE = "wardrobe_manifest.json"

CONFIG_SCHEMA = "wardrobe_bridge.config"
CONFIG_VERSION = 1

FUR_PROFILE_SCHEMA = "wardrobe_bridge.fur_profile"
FUR_PROFILE_VERSION = 1
