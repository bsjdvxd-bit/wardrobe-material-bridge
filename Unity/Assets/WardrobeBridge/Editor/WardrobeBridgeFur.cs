// Wardrobe Bridge - fur transfer (Unity 2022.3 Editor). lilToon is addressed only through
// shader / property names carried by the manifest, so there is no compile-time dependency.
//
// 1. Import (automatic, part of the manifest import): one fur material per part is written to
//    <root>/Fur/Fur_<part>.mat - a clone of the declared template .mat (passes, keywords, textures
//    and UV ST preserved) with only the profile's values changed. No template and no fur shader
//    is an ERROR; fur is never replaced by flat cloth.
// 2. Apply (explicit): Tools > Wardrobe Bridge > Apply Fur To Selected Copy, or
//    WardrobeBridgeFur.ApplyToRenderer(renderer, manifestPath, root, slotOverrides, report).
//    For a mixed slot a DERIVED mesh asset is created in which only the triangles inside the
//    density mask move to a new sub-mesh. Vertices, UVs, skin weights, bind poses and blend
//    shapes are copied untouched; the original mesh, model import and prefab are never edited.
// Batch: -executeMethod WardrobeBridge.WardrobeBridgeFur.BatchApply -wbManifest <json>
//        -wbRoot Assets/<target>/<export_name> -wbScene Assets/x.unity -wbObject "Root/Body" [-wbSlots "jacket=0;boots=1"] [-wbSaveScene]
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

namespace WardrobeBridge
{
    public static partial class WardrobeBridgeImporter
    {
        static partial void ImportFur(WbManifest manifest, string exportDir, string root, HashSet<string> owned, WbOptions options, WbReport report, ref bool handled)
        {
            handled = true;
            WardrobeBridgeFur.BuildMaterials(manifest, root, owned, options, report);
        }
    }

    public static class WardrobeBridgeFur
    {
        public static string MaterialPath(string root, WbFurPart part) { return root + "/Fur/" + part.target_material + ".mat"; }

        // ------------------------------------------------------------------ materials
        public static void BuildMaterials(WbManifest manifest, string root, HashSet<string> owned, WbOptions options, WbReport report)
        {
            if (manifest.fur.parts.Length == 0)
            {
                if (manifest.fur.required) report.Error("fur_required_absent", "fur", "Fur is required for this handoff but the manifest has no fur part.");
                return;
            }
            Directory.CreateDirectory(WardrobeBridgeImporter.FullPath(root + "/Fur"));
            foreach (var part in manifest.fur.parts)
            {
                string scope = "fur:" + part.name;
                if (!System.Text.RegularExpressions.Regex.IsMatch(part.target_material ?? "", "^[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}$")) { report.Error("unsafe_name", scope, "Unsafe fur material name."); continue; }
                Material mat = CreateBase(part, scope, report);
                if (mat == null) continue;
                mat.name = part.target_material;
                foreach (var op in part.ops ?? new WbFurOp[0]) ApplyOp(mat, op, part.range_policy, scope, report);
                foreach (var t in part.textures ?? new WbFurTexture[0])
                {
                    var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(root + "/" + t.texture);
                    if (texture == null) { report.Error("fur_texture_missing", scope, "Texture for " + t.role + " was not imported: " + t.texture); continue; }
                    if (!mat.HasProperty(t.property)) { report.Error("fur_property_missing", scope, "Fur shader has no texture property '" + t.property + "' (" + t.role + ")."); continue; }
                    mat.SetTexture(t.property, texture);
                }
                if (part.strategy == "mask" && !HasTextureRole(part, "mask"))
                    report.Error("fur_mask_unbound", scope, "Strategy 'mask' needs the density mask bound; without it fur would cover the whole slot.");
                WardrobeBridgeImporter.SaveMaterial(mat, MaterialPath(root, part), owned, options, report);
                report.Info("fur_material", scope, part.length_mm.ToString("0.00") + " mm (" + part.length_source + "), strategy " + part.strategy + ", covers " + (part.coverage_ratio * 100f).ToString("0.0") + "% of '" + part.source_material + "'.");
            }
        }

        static bool HasTextureRole(WbFurPart part, string role)
        {
            foreach (var t in part.textures ?? new WbFurTexture[0]) if (t.role == role) return true;
            return false;
        }

        static Material CreateBase(WbFurPart part, string scope, WbReport report)
        {
            var names = new List<string>(part.shader_names ?? new string[0]);
            if (!string.IsNullOrEmpty(part.template_material))
            {
                var template = AssetDatabase.LoadAssetAtPath<Material>(part.template_material);
                if (template != null)
                {
                    if (names.Count > 0 && !names.Contains(template.shader.name))
                        report.Warn("fur_template_shader", scope, "Template uses shader '" + template.shader.name + "', which is not one of the profile's fur shaders (" + string.Join(", ", names.ToArray()) + ").");
                    return new Material(template);
                }
                report.Warn("fur_template_missing", scope, "Template material not found: " + part.template_material + ". Falling back to the fur shader with its default look.");
            }
            foreach (string name in names)
            {
                Shader shader = Shader.Find(name);
                if (shader != null)
                {
                    report.Warn("fur_shader_defaults", scope, "No template material: created from '" + name + "' with shader defaults. Colours, noise texture and lighting settings are NOT tuned.");
                    return new Material(shader);
                }
            }
            report.Error("fur_shader_missing", scope, "No fur template and none of the fur shaders (" + string.Join(", ", names.ToArray()) + ") is installed. The part is NOT exported as flat cloth; install lilToon or set a template material.");
            return null;
        }

        static void ApplyOp(Material mat, WbFurOp op, string policy, string scope, WbReport report)
        {
            if (!mat.HasProperty(op.property)) { report.Error("fur_property_missing", scope, "Fur shader '" + mat.shader.name + "' has no property '" + op.property + "'."); return; }
            if (op.kind == "vector_w")
            {
                Vector4 v = mat.GetVector(op.property);
                v.w = op.value;
                mat.SetVector(op.property, v);
            }
            else if (op.kind == "tex_scale") mat.SetTextureScale(op.property, new Vector2(op.value, op.value2));
            else if (op.kind == "float")
            {
                float value = op.value;
                int index = mat.shader.FindPropertyIndex(op.property);
                if (index >= 0 && mat.shader.GetPropertyType(index) == ShaderPropertyType.Range)
                {
                    Vector2 limits = mat.shader.GetPropertyRangeLimits(index);
                    if (value < limits.x || value > limits.y)
                    {
                        string text = op.property + " = " + value + " is outside the shader range [" + limits.x + ", " + limits.y + "]";
                        if (policy == "error") { report.Error("fur_range", scope, text + "."); return; }
                        if (policy == "clamp") { value = Mathf.Clamp(value, limits.x, limits.y); report.Warn("fur_range", scope, text + "; clamped to " + value + "."); }
                        else report.Warn("fur_range", scope, text + "; written as requested (the installed shader may ignore the excess).");
                    }
                }
                mat.SetFloat(op.property, value);
            }
            else report.Warn("fur_op_unknown", scope, "Unknown operation kind '" + op.kind + "' ignored.");
        }

        // ------------------------------------------------------------------ apply to a renderer copy
        [MenuItem("Tools/Wardrobe Bridge/Apply Fur To Selected Copy...")]
        static void MenuApply()
        {
            var go = Selection.activeGameObject;
            var renderer = go != null ? go.GetComponent<Renderer>() : null;
            if (renderer == null) { EditorUtility.DisplayDialog("Wardrobe Bridge", "Select the scene COPY of the worn mesh (an object with a renderer).", "OK"); return; }
            string manifest = EditorUtility.OpenFilePanel("Wardrobe Bridge manifest of the export", "", "json");
            if (string.IsNullOrEmpty(manifest)) return;
            string folder = EditorUtility.OpenFolderPanel("Import root (the folder containing wardrobe_bridge_report.json)", Application.dataPath, "");
            string dataPath = Application.dataPath.Replace('\\', '/');
            folder = (folder ?? "").Replace('\\', '/');
            if (!folder.StartsWith(dataPath + "/")) return;
            var report = new WbReport();
            ApplyToRenderer(renderer, manifest, "Assets" + folder.Substring(dataPath.Length), null, report);
            EditorUtility.DisplayDialog("Wardrobe Bridge", "Fur apply finished: " + report.errors + " error(s), " + report.warnings + " warning(s). See the Console.", "OK");
        }

        public static void BatchApply()
        {
            var report = new WbReport();
            int code = 1;
            try
            {
                string scenePath = WardrobeBridgeImporter.Arg("-wbScene"), objectPath = WardrobeBridgeImporter.Arg("-wbObject");
                var scene = EditorSceneManager.OpenScene(scenePath);
                var go = GameObject.Find(objectPath);
                var renderer = go != null ? go.GetComponent<Renderer>() : null;
                if (renderer == null) report.Error("apply_target", "fur", "No renderer at '" + objectPath + "' in " + scenePath + ".");
                else if (ApplyToRenderer(renderer, WardrobeBridgeImporter.Arg("-wbManifest"), WardrobeBridgeImporter.Arg("-wbRoot"), WardrobeBridgeImporter.Arg("-wbSlots"), report)
                         && WardrobeBridgeImporter.HasArg("-wbSaveScene"))
                    EditorSceneManager.SaveScene(scene);
                code = report.errors == 0 ? 0 : 1;
            }
            catch (Exception e) { Debug.LogError("[WardrobeBridge] batch fur apply failed: " + e); }
            if (Application.isBatchMode) EditorApplication.Exit(code);
        }

        /// Assign the generated fur materials to a renderer COPY. slotOverrides: "partName=slotIndex;..." or null
        /// to match by material name. Returns true when every fur part of the manifest was applied.
        public static bool ApplyToRenderer(Renderer renderer, string manifestPath, string root, string slotOverrides, WbReport report)
        {
            if (renderer == null || EditorUtility.IsPersistent(renderer)) { report.Error("apply_target", "fur", "Target must be a renderer in a scene (a copy of the worn mesh), not a project asset."); return false; }
            var manifest = WardrobeBridgeImporter.LoadManifest(Path.GetFullPath(manifestPath), report);
            if (manifest == null) return false;
            var skinned = renderer as SkinnedMeshRenderer;
            var filter = renderer.GetComponent<MeshFilter>();
            Mesh source = skinned != null ? skinned.sharedMesh : filter != null ? filter.sharedMesh : null;
            if (source == null) { report.Error("apply_mesh", "fur", "The renderer has no mesh."); return false; }
            string exportDir = Path.GetDirectoryName(Path.GetFullPath(manifestPath));
            var materials = new List<Material>(renderer.sharedMaterials);
            var overrides = ParseSlots(slotOverrides);
            Mesh derived = null;
            int applied = 0;

            foreach (var part in manifest.fur.parts)
            {
                string scope = "fur:" + part.name;
                var furMaterial = AssetDatabase.LoadAssetAtPath<Material>(MaterialPath(root, part));
                if (furMaterial == null) { report.Error("fur_material_missing", scope, "Run the manifest import first; missing " + MaterialPath(root, part)); continue; }
                int slot = FindSlot(part, materials, source.subMeshCount, overrides);
                if (slot < 0) { report.Error("fur_slot_not_found", scope, "No material slot of '" + renderer.name + "' is named like " + string.Join(" / ", part.match_names ?? new string[0]) + ". Pass slotOverrides, e.g. \"" + part.name + "=0\"."); continue; }
                if (part.strategy != "split_submesh")
                {
                    materials[slot] = furMaterial;   // whole_slot, or mask strategy with the mask bound in the material
                    applied++;
                    report.Info("fur_applied", scope, "Slot " + slot + " now uses " + furMaterial.name + " (" + part.strategy + ").");
                    continue;
                }
                if (source.GetTopology(slot) != MeshTopology.Triangles) { report.Error("fur_topology", scope, "Sub-mesh " + slot + " is not a triangle list."); continue; }
                if (derived == null) { derived = UnityEngine.Object.Instantiate(source); derived.name = source.name + "_FurSplit"; }
                var masks = LoadMasks(part, exportDir, scope, report);
                if (masks == null) continue;
                var uvs = new List<Vector2>();
                derived.GetUVs(Mathf.Clamp(part.uv_index, 0, 7), uvs);
                if (uvs.Count != derived.vertexCount)
                {
                    report.Warn("fur_uv_channel", scope, "UV channel " + part.uv_index + " ('" + part.uv_map + "') is missing on the Unity mesh; channel 0 is used.");
                    derived.GetUVs(0, uvs);
                    if (uvs.Count != derived.vertexCount) { report.Error("fur_no_uv", scope, "The mesh has no UVs; the density mask cannot be applied."); continue; }
                }
                int[] triangles = derived.GetTriangles(slot);
                var keep = new List<int>(triangles.Length);
                var fur = new List<int>();
                for (int i = 0; i + 2 < triangles.Length; i += 3)
                {
                    Vector2 c = (uvs[triangles[i]] + uvs[triangles[i + 1]] + uvs[triangles[i + 2]]) / 3f;
                    var target = InsideMask(masks, c, part.threshold_byte) ? fur : keep;
                    target.Add(triangles[i]); target.Add(triangles[i + 1]); target.Add(triangles[i + 2]);
                }
                if (fur.Count == 0) { report.Error("fur_no_triangles", scope, "No triangle of slot " + slot + " lies inside the density mask. Wrong slot, UV channel or a mesh with changed UVs."); continue; }
                float ratio = fur.Count / (float)triangles.Length, expected = part.triangles > 0 ? part.fur_triangles / (float)part.triangles : ratio;
                if (Mathf.Abs(ratio - expected) > 0.1f) report.Warn("fur_ratio", scope, "Unity moved " + (ratio * 100f).ToString("0.0") + "% of the slot's triangles to fur, Blender had " + (expected * 100f).ToString("0.0") + "%. Check that this mesh matches the exported one.");
                if (keep.Count == 0) { materials[slot] = furMaterial; }
                else
                {
                    int added = derived.subMeshCount;
                    derived.subMeshCount = added + 1;
                    derived.SetTriangles(keep, slot);
                    derived.SetTriangles(fur, added);
                    while (materials.Count < added) materials.Add(null);
                    if (materials.Count == added) materials.Add(furMaterial); else materials[added] = furMaterial;
                }
                applied++;
                report.Info("fur_applied", scope, (fur.Count / 3) + " of " + (triangles.Length / 3) + " triangles of slot " + slot + " carry " + furMaterial.name + "; the rest keep '" + (materials[slot] != null ? materials[slot].name : "none") + "'.");
            }

            Undo.RecordObject(renderer, "Wardrobe Bridge fur");
            if (derived != null)
            {
                if (derived.vertexCount != source.vertexCount || derived.blendShapeCount != source.blendShapeCount || derived.bindposes.Length != source.bindposes.Length)
                { report.Error("fur_copy_integrity", "fur", "Derived mesh lost vertex, blend-shape or bind-pose data; nothing was assigned."); return false; }
                string meshPath = root + "/Fur/Meshes/" + SafeFile(renderer.name) + "_" + SafeFile(source.name) + "_FurSplit.asset";
                Directory.CreateDirectory(WardrobeBridgeImporter.FullPath(root + "/Fur/Meshes"));
                var existing = AssetDatabase.LoadAssetAtPath<Mesh>(meshPath);
                if (existing != null) { EditorUtility.CopySerialized(derived, existing); UnityEngine.Object.DestroyImmediate(derived); derived = existing; EditorUtility.SetDirty(derived); }
                else AssetDatabase.CreateAsset(derived, meshPath);
                var owned = WardrobeBridgeImporter.LoadState(root);
                owned.Add(meshPath);
                WardrobeBridgeImporter.SaveState(root, owned);
                if (skinned != null) { Undo.RecordObject(skinned, "Wardrobe Bridge fur"); skinned.sharedMesh = derived; }
                else { Undo.RecordObject(filter, "Wardrobe Bridge fur"); filter.sharedMesh = derived; }
                report.Info("fur_mesh", "fur", meshPath + " (" + derived.subMeshCount + " sub-meshes, " + derived.vertexCount + " vertices, " + derived.blendShapeCount + " blend shapes unchanged).");
            }
            renderer.sharedMaterials = materials.ToArray();
            EditorUtility.SetDirty(renderer);
            AssetDatabase.SaveAssets();
            return applied == manifest.fur.parts.Length && applied > 0;
        }

        static Dictionary<string, int> ParseSlots(string text)
        {
            var map = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            foreach (string pair in (text ?? "").Split(new[] { ';', ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string[] kv = pair.Split('=');
                int index;
                if (kv.Length == 2 && int.TryParse(kv[1].Trim(), out index)) map[kv[0].Trim()] = index;
            }
            return map;
        }

        static int FindSlot(WbFurPart part, List<Material> materials, int subMeshCount, Dictionary<string, int> overrides)
        {
            int index;
            if (overrides.TryGetValue(part.name, out index)) return index >= 0 && index < subMeshCount ? index : -1;
            for (int i = 0; i < materials.Count && i < subMeshCount; i++)
            {
                if (materials[i] == null) continue;
                string name = materials[i].name.Replace(" (Instance)", "").Trim();
                foreach (string candidate in part.match_names ?? new string[0])
                    if (string.Equals(name, candidate, StringComparison.OrdinalIgnoreCase)) return i;
            }
            return -1;
        }

        class Mask { public int tileU, tileV, width, height; public Color32[] pixels; }

        static List<Mask> LoadMasks(WbFurPart part, string exportDir, string scope, WbReport report)
        {
            var list = new List<Mask>();
            foreach (var m in part.masks ?? new WbFurMask[0])
            {
                string file = WardrobeBridgeImporter.IsSafeRelative(m.texture) ? Path.Combine(exportDir, m.texture) : null;
                if (file == null || !File.Exists(file)) { report.Error("fur_mask_missing", scope, "Density mask not found in the export folder: " + m.texture); return null; }
                var texture = new Texture2D(2, 2, TextureFormat.RGBA32, false, true);
                bool ok = texture.LoadImage(File.ReadAllBytes(file), false);
                var mask = new Mask { tileU = m.tile_u, tileV = m.tile_v, width = texture.width, height = texture.height, pixels = ok ? texture.GetPixels32() : null };
                UnityEngine.Object.DestroyImmediate(texture);
                if (!ok || mask.width != m.width || mask.height != m.height) { report.Error("fur_mask_decode", scope, "Density mask could not be decoded at its exported size: " + m.texture); return null; }
                list.Add(mask);
            }
            if (list.Count == 0) { report.Error("fur_mask_missing", scope, "The part has no density mask."); return null; }
            return list;
        }

        /// Same rule the exporter replays: nearest texel at the triangle's UV centroid, per UDIM tile.
        static bool InsideMask(List<Mask> masks, Vector2 centroid, int thresholdByte)
        {
            int tileU = Mathf.FloorToInt(centroid.x), tileV = Mathf.FloorToInt(centroid.y);
            foreach (var mask in masks)
            {
                if (mask.tileU != tileU || mask.tileV != tileV) continue;
                int x = Mathf.Clamp((int)((centroid.x - tileU) * mask.width), 0, mask.width - 1);
                int y = Mathf.Clamp((int)((centroid.y - tileV) * mask.height), 0, mask.height - 1);
                return mask.pixels[y * mask.width + x].r >= thresholdByte;
            }
            return false;
        }

        static string SafeFile(string name)
        {
            var chars = (name ?? "mesh").ToCharArray();
            for (int i = 0; i < chars.Length; i++) if (!(char.IsLetterOrDigit(chars[i]) && chars[i] < 128) && chars[i] != '_' && chars[i] != '-') chars[i] = '_';
            return new string(chars);
        }
    }
}
