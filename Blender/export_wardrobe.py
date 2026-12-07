"""Wardrobe Bridge command line entry.

Inside Blender (the .blend is opened read-only in memory and never saved):

    blender -b Summer.blend --python-exit-code 3 --python export_wardrobe.py -- \
        export --config profiles/outfit83.config.json --out /results/bridge/outfit83 \
        [--asset-root /path/to/author/folder]

    blender -b any.blend --python export_wardrobe.py -- inspect --out /results/bridge/inspect.json

Without Blender (plain Python 3.8+), to check a config and its fur profile:

    python export_wardrobe.py validate --config profiles/christmas.config.json

Exit codes: 0 ok / warnings only, 1 errors, 2 blocked (handoff must not be used), 3 crash.
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from wardrobe_bridge import MANIFEST_FILE  # noqa: E402
from wardrobe_bridge.config import load_config  # noqa: E402
from wardrobe_bridge.core import BridgeError, dump_json  # noqa: E402


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="export_wardrobe.py", description="Blender -> Unity clothing material handoff")
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="export configured materials, textures and fur data (needs Blender)")
    export.add_argument("--config", required=True)
    export.add_argument("--out", required=True, help="export folder (created; only files of this export are written)")
    export.add_argument("--asset-root", action="append", default=[], help="folder for 'file' maps declared in the config (repeatable)")
    inspect = sub.add_parser("inspect", help="dump materials, images and hair systems of the open .blend (needs Blender)")
    inspect.add_argument("--out", required=True)
    validate = sub.add_parser("validate", help="validate a config and its fur profile (plain Python)")
    validate.add_argument("--config", required=True)
    return parser.parse_args(argv)


def main(argv):
    args = parse_args(argv)
    if args.command == "validate":
        config = load_config(args.config)
        fur = config["fur"]
        print("config ok: export_name=%s materials=%d fur_parts=%s" % (
            config["export_name"], len(config["materials"]), "none" if fur is None else len(fur["parts"])))
        return 0
    try:
        from wardrobe_bridge import blender_export
    except ImportError as exc:
        raise BridgeError("the '%s' command must run inside Blender (bpy and numpy are required): %s" % (args.command, exc))
    if args.command == "inspect":
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(dump_json(blender_export.inspect_scene()))
        print("[wardrobe-bridge] inspection written to %s" % args.out)
        return 0
    config = load_config(args.config)
    exporter = blender_export.Exporter(config, args.out, args.asset_root)
    manifest = exporter.run()
    blender_export.print_issues(manifest["issues"])
    print("[wardrobe-bridge] status=%s textures=%d materials=%d fur_parts=%d manifest=%s" % (
        manifest["status"], len(manifest["textures"]), len(manifest["materials"]), len(manifest["fur"]["parts"]),
        os.path.join(exporter.out_dir, MANIFEST_FILE)))
    return blender_export.exit_code(manifest)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    try:
        code = main(arguments)
    except BridgeError as error:
        print("[wardrobe-bridge] ERROR %s" % error)
        code = 1
    sys.exit(code)
