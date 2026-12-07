"""Blender sidebar for exporting a Wardrobe Bridge material manifest."""
bl_info = {
    "name": "Wardrobe Bridge", "author": "Wardrobe Bridge contributors",
    "version": (1, 0, 0), "blender": (4, 5, 0), "category": "Import-Export",
    "location": "3D Viewport > Sidebar > Wardrobe",
}

import tempfile
from pathlib import Path

import bpy
from .wardrobe_bridge.config import load_config, parse_config
from .wardrobe_bridge.blender_export import Exporter, exit_code


class WBSettings(bpy.types.PropertyGroup):
    folder: bpy.props.StringProperty(name="輸出位置", subtype="DIR_PATH")
    profile: bpy.props.StringProperty(name="進階設定檔", subtype="FILE_PATH")
    asset_root: bpy.props.StringProperty(name="外部貼圖目錄", subtype="DIR_PATH")
    status: bpy.props.StringProperty(options={"SKIP_SAVE"})
    last_manifest: bpy.props.StringProperty(options={"SKIP_SAVE"})
    advanced: bpy.props.BoolProperty(name="使用進階設定檔", default=False)


class WBExport(bpy.types.Operator):
    bl_idname = "wardrobe_bridge.export_materials"
    bl_label = "匯出服裝材質"

    def execute(self, context):
        settings = context.scene.wardrobe_bridge_ui
        settings.last_manifest = ""
        try:
            if not settings.folder.strip():
                raise ValueError("請先選擇輸出位置。")
            root = Path(bpy.path.abspath(settings.folder))
            if settings.advanced and not settings.profile:
                raise ValueError("請選取 JSON 設定檔，或取消「使用進階設定檔」。")
            if settings.advanced and settings.profile:
                config = load_config(bpy.path.abspath(settings.profile))
            else:
                names = sorted({slot.material.name for obj in context.selected_objects if obj.type == "MESH"
                                for slot in obj.material_slots if slot.material})
                if not names:
                    raise ValueError("請先選取有材質的服裝網格，或指定設定檔。")
                config = parse_config({
                    "schema": "wardrobe_bridge.config", "schema_version": 1, "export_name": "garment",
                    "materials": [{"source": name, "target": f"Cloth_{i:02}", "shader_profile": "textile_print"}
                                  for i, name in enumerate(names, 1)],
                })
            root.mkdir(parents=True, exist_ok=True)
            target = root / config["export_name"]
            if target.exists():
                raise ValueError(f"{target.name} 已存在，請選新的輸出位置。")
            roots = [bpy.path.abspath(settings.asset_root)] if settings.advanced and settings.profile and settings.asset_root else []
            with tempfile.TemporaryDirectory(prefix=".wardrobe-", dir=root) as staging:
                temp = Path(staging) / "export"
                manifest = Exporter(config, str(temp), roots).run()
                if exit_code(manifest):
                    reasons = [x["message"] for x in manifest["issues"] if x["severity"] in {"error", "blocking"}]
                    raise ValueError("匯出未通過：" + " / ".join(reasons or [manifest["status"]]))
                temp.rename(target)
            warnings = sum(issue["severity"] == "warning" for issue in manifest["issues"])
            settings.last_manifest = str(target / "wardrobe_manifest.json")
            settings.status = f"已匯出 {len(manifest['materials'])} 個材質，{warnings} 項警告。"
            self.report({"INFO"}, settings.status)
            return {"FINISHED"}
        except Exception as exc:
            settings.status = str(exc)
            self.report({"ERROR"}, settings.status)
            return {"CANCELLED"}


class WBPanel(bpy.types.Panel):
    bl_label = "Wardrobe Bridge"
    bl_idname = "VIEW3D_PT_wardrobe_bridge"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Wardrobe"

    def draw(self, context):
        ui = self.layout
        settings = context.scene.wardrobe_bridge_ui
        meshes = [obj for obj in context.selected_objects if obj.type == "MESH"]
        ui.label(text=f"已選取 {len(meshes)} 個網格" if meshes else "請先在 3D 視窗點選衣服。")
        ui.prop(settings, "folder")
        ui.prop(settings, "advanced")
        if settings.advanced:
            ui.prop(settings, "profile")
            ui.prop(settings, "asset_root")
        row = ui.row()
        row.enabled = bool(settings.folder and (settings.profile if settings.advanced else meshes))
        row.operator(WBExport.bl_idname)
        if settings.status:
            ui.label(text=settings.status)
        if settings.last_manifest:
            ui.operator("wm.path_open", text="開啟資料夾，查看 Unity 匯入清單", icon="FILE_FOLDER").filepath = str(Path(settings.last_manifest).parent)


classes = (WBSettings, WBExport, WBPanel)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.wardrobe_bridge_ui = bpy.props.PointerProperty(type=WBSettings)


def unregister():
    del bpy.types.Scene.wardrobe_bridge_ui
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
