// Wardrobe Bridge - Unity 2022.3 (Built-in RP) Editor importer for a wardrobe_manifest.json
// written by export_wardrobe.py. No third-party packages are referenced.
//
// Menu:  Tools > Wardrobe Bridge > Import Manifest...
// Batch: Unity -batchmode -projectPath <project> -quit \
//          -executeMethod WardrobeBridge.WardrobeBridgeImporter.BatchImport \
//          -wbManifest <export folder>/wardrobe_manifest.json -wbTarget Assets/WardrobeBridge \
//          [-wbOverwrite] [-wbAllowBlocked] [-wbKeepMaterials]
//
// Everything is written below <target>/<export_name>/ only. Source models, their
// import settings, existing materials and renderer bindings are never modified.
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace WardrobeBridge
{
    // Field names mirror the JSON keys on purpose (JsonUtility maps by name).
    [Serializable] public class WbIssue { public string severity; public string code; public string scope; public string message; }
    [Serializable] public class WbTexture
    {
        public string path; public string sha256; public string hash_kind; public int width; public int height;
        public int bit_depth; public string format; public string intent; public string source_name; public string source_kind;
        public int max_size; public string compression; public int aniso_level; public string wrap; public bool unity_import;
    }
    [Serializable] public class WbSlot { public string role; public string kind; public string texture; public string channel; public bool approximate; public string[] missing; }
    [Serializable] public class WbBinding { public string role; public string property; }
    [Serializable] public class WbFloat { public string name; public float value; }
    [Serializable] public class WbPrint
    {
        public string name; public string ink_mask; public string ink_source; public float ink_coverage;
        public float u_min; public float v_min; public float u_max; public float v_max;
        public string sheen_mode; public float sheen_strength; public float sheen_tint;
        public float ink_smoothness_scale; public float ink_smoothness_max; public float ink_diffuse_keep; public bool baked;
    }
    [Serializable] public class WbMaterial
    {
        public string source; public string target; public string graph_status; public string shader_profile;
        public string template_material; public WbBinding[] bindings; public WbFloat[] set_floats; public string[] keywords;
        public string alpha_mode; public float alpha_cutoff; public bool double_sided;
        public string base_color; public float[] base_color_factor; public string normal; public float normal_strength;
        public string metallic_smoothness; public float metallic_factor; public float smoothness_factor; public string opacity;
        public bool specular_highlights; public bool reflections; public WbPrint[] prints; public WbSlot[] slots;
    }
    [Serializable] public class WbFurOp { public string kind; public string property; public float value; public float value2; }
    [Serializable] public class WbFurTexture { public string property; public string texture; public string role; }
    [Serializable] public class WbFurMask { public int tile_u; public int tile_v; public int udim; public string texture; public int width; public int height; }
    [Serializable] public class WbFurPart
    {
        public string name; public string target_material; public string source_material; public string cloth_target;
        public string[] match_names; public string[] regions; public string strategy; public bool mixed; public float coverage_ratio;
        public int threshold_byte; public int fur_triangles; public int triangles; public float mismatch_ratio;
        public string uv_map; public int uv_index; public WbFurMask[] masks;
        public string template_material; public string[] shader_names; public bool require_shader;
        public float length_mm; public string length_source; public string range_policy;
        public WbFurOp[] ops; public WbFurTexture[] textures;
    }
    [Serializable] public class WbFur { public bool required; public string status; public WbFurPart[] parts; }
    [Serializable] public class WbManifest
    {
        public string schema; public int schema_version; public string tool_version; public string export_name; public string status;
        public WbTexture[] textures; public WbMaterial[] materials; public WbFur fur; public WbIssue[] issues;
    }
    [Serializable] public class WbState { public List<string> files = new List<string>(); }

    [Serializable] public class WbReport
    {
        public string manifest; public string root; public int errors; public int warnings;
        public List<string> assets = new List<string>();
        public List<WbIssue> issues = new List<WbIssue>();
        public void Add(string severity, string code, string scope, string message)
        {
            issues.Add(new WbIssue { severity = severity, code = code, scope = scope, message = message });
            if (severity == "error") { errors++; Debug.LogError("[WardrobeBridge] " + code + " " + scope + ": " + message); }
            else if (severity == "warning") { warnings++; Debug.LogWarning("[WardrobeBridge] " + code + " " + scope + ": " + message); }
            else Debug.Log("[WardrobeBridge] " + code + " " + scope + ": " + message);
        }
        public void Error(string code, string scope, string message) { Add("error", code, scope, message); }
        public void Warn(string code, string scope, string message) { Add("warning", code, scope, message); }
        public void Info(string code, string scope, string message) { Add("info", code, scope, message); }
    }

    public class WbOptions { public bool overwrite; public bool allowBlocked; public bool keepMaterials; }

    public static partial class WardrobeBridgeImporter
    {
        public const string ManifestSchema = "wardrobe_bridge.manifest";
        public const int ManifestVersion = 1;
        public const string StateFile = "wardrobe_bridge_state.json";
        public const string ReportFile = "wardrobe_bridge_report.json";
        public const string TextileShader = "WardrobeBridge/TextilePrint";
        static readonly Regex SafeName = new Regex("^[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}$");
        static readonly Regex SafeSegment = new Regex("^[A-Za-z0-9_.\\-~]+$");

        // Implemented in WardrobeBridgeFur.cs; compiled away when that file is absent.
        static partial void ImportFur(WbManifest manifest, string exportDir, string root, HashSet<string> owned, WbOptions options, WbReport report, ref bool handled);

        // ------------------------------------------------------------------ entry points
        [MenuItem("Tools/Wardrobe Bridge/Import Manifest...")]
        static void MenuImport()
        {
            ChooseImport();
        }

        internal static WbReport ChooseImport()
        {
            string manifest = EditorUtility.OpenFilePanel("選擇從 Blender 匯出的 wardrobe_manifest.json", "", "json");
            if (string.IsNullOrEmpty(manifest)) return null;
            string folder = EditorUtility.OpenFolderPanel("選擇材質儲存位置（選目前的 Assets 即可）", Application.dataPath, "");
            if (string.IsNullOrEmpty(folder)) return null;
            string dataPath = Application.dataPath.Replace('\\', '/');
            folder = folder.Replace('\\', '/');
            if (folder != dataPath && !folder.StartsWith(dataPath + "/")) { EditorUtility.DisplayDialog("Wardrobe Bridge", "請選此專案的 Assets 或其子資料夾。", "確定"); return null; }
            var parent = "Assets" + folder.Substring(dataPath.Length);
            try
            {
                var header = LoadManifest(manifest, new WbReport());
                if (header == null) throw new ArgumentException("請選擇 Wardrobe Bridge 匯出的 wardrobe_manifest.json。");
                var root = ResolveRoot(parent, header.export_name, new WbReport());
                if (root == null) throw new ArgumentException("這份清單的輸出名稱無效。");
                if (Directory.Exists(FullPath(root)) && !EditorUtility.DisplayDialog("更新已有的匯入？",
                    root + " 已存在。更新會影響使用這批材質的物件。匯入另一件衣服時，請取消後選不同資料夾。", "更新這批材質", "取消"))
                    return null;
            }
            catch (Exception e) { EditorUtility.DisplayDialog("清單讀取失敗", e.Message, "確定"); return null; }
            var report = Import(manifest, parent, new WbOptions());
            EditorUtility.DisplayDialog("Wardrobe Bridge", "匯入完成，" + report.errors + " 項錯誤、" + report.warnings + " 項提醒。\n" +
                (string.IsNullOrEmpty(report.root) ? "請查看 Console。" : report.root + "/" + ReportFile), "確定");
            return report;
        }

        public static void BatchImport()
        {
            string manifest = Arg("-wbManifest"), target = Arg("-wbTarget") ?? "Assets/WardrobeBridge";
            var options = new WbOptions { overwrite = HasArg("-wbOverwrite"), allowBlocked = HasArg("-wbAllowBlocked"), keepMaterials = HasArg("-wbKeepMaterials") };
            int code = 1;
            try
            {
                if (string.IsNullOrEmpty(manifest)) throw new ArgumentException("-wbManifest <path> is required");
                var report = Import(manifest, target, options);
                code = report.errors == 0 ? 0 : 1;
                Debug.Log("[WardrobeBridge] batch import done: errors=" + report.errors + " warnings=" + report.warnings + " root=" + report.root);
            }
            catch (Exception e) { Debug.LogError("[WardrobeBridge] batch import failed: " + e); }
            if (Application.isBatchMode) EditorApplication.Exit(code);
        }

        public static string Arg(string name)
        {
            string[] args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++) if (args[i] == name) return args[i + 1];
            return null;
        }
        public static bool HasArg(string name) { return Array.IndexOf(Environment.GetCommandLineArgs(), name) >= 0; }

        // ------------------------------------------------------------------ import
        public static WbReport Import(string manifestPath, string targetParent, WbOptions options)
        {
            var report = new WbReport { manifest = Path.GetFileName(manifestPath) };
            try { ImportInner(Path.GetFullPath(manifestPath), targetParent, options ?? new WbOptions(), report); }
            catch (Exception e) { report.Error("exception", "import", e.ToString()); }
            if (!string.IsNullOrEmpty(report.root) && Directory.Exists(FullPath(report.root)))
            {
                File.WriteAllText(FullPath(report.root + "/" + ReportFile), JsonUtility.ToJson(report, true), new UTF8Encoding(false));
                AssetDatabase.ImportAsset(report.root + "/" + ReportFile);
            }
            return report;
        }

        public static WbManifest LoadManifest(string manifestPath, WbReport report)
        {
            var manifest = JsonUtility.FromJson<WbManifest>(File.ReadAllText(manifestPath, Encoding.UTF8));
            if (manifest == null || manifest.schema != ManifestSchema || manifest.schema_version != ManifestVersion)
            {
                report.Error("manifest_schema", "manifest", "Expected schema " + ManifestSchema + " version " + ManifestVersion + ".");
                return null;
            }
            manifest.textures = manifest.textures ?? new WbTexture[0];
            manifest.materials = manifest.materials ?? new WbMaterial[0];
            manifest.issues = manifest.issues ?? new WbIssue[0];
            if (manifest.fur == null) manifest.fur = new WbFur();
            manifest.fur.parts = manifest.fur.parts ?? new WbFurPart[0];
            return manifest;
        }

        static void ImportInner(string manifestPath, string targetParent, WbOptions options, WbReport report)
        {
            var manifest = LoadManifest(manifestPath, report);
            if (manifest == null) return;
            if (manifest.status == "blocked" && !options.allowBlocked)
            {
                report.Error("manifest_blocked", "manifest", "The exporter marked this handoff as blocked; fix the blocking issues or pass -wbAllowBlocked to import what exists.");
                foreach (var issue in manifest.issues) if (issue.severity == "blocking") report.Error("exporter_" + issue.code, issue.scope, issue.message);
                return;
            }
            foreach (var issue in manifest.issues)
                if (issue.severity != "info") report.Warn("exporter_" + issue.code, issue.scope, "[" + issue.severity + "] " + issue.message);

            string root = ResolveRoot(targetParent, manifest.export_name, report);
            if (root == null) return;
            report.root = root;
            string exportDir = Path.GetDirectoryName(manifestPath);
            Directory.CreateDirectory(FullPath(root));
            var owned = LoadState(root);

            // 1. copy files (byte for byte) and remember which ones belong to this import
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var imported = new Dictionary<string, WbTexture>();
            foreach (var t in manifest.textures)
            {
                if (!t.unity_import) continue;
                if (!IsSafeRelative(t.path)) { report.Error("unsafe_path", "texture:" + t.path, "Rejected an unsafe relative path."); continue; }
                if (!seen.Add(t.path)) { report.Error("path_collision", "texture:" + t.path, "Two manifest textures map to the same file (case-insensitive)."); continue; }
                if (CopyOwned(Path.Combine(exportDir, t.path), root + "/" + t.path, t.hash_kind == "file" ? t.sha256 : null, owned, options, report, "texture:" + t.path))
                    imported[t.path] = t;
            }
            AssetDatabase.Refresh();
            foreach (var pair in imported) ConfigureTexture(pair.Value, root + "/" + pair.Key, report);

            // 2. materials
            Directory.CreateDirectory(FullPath(root + "/Materials"));
            foreach (var m in manifest.materials)
            {
                if (!SafeName.IsMatch(m.target ?? "")) { report.Error("unsafe_name", "material:" + m.target, "Rejected an unsafe material target name."); continue; }
                Func<string, Texture2D> tex = rel => string.IsNullOrEmpty(rel) || !imported.ContainsKey(rel) ? null : AssetDatabase.LoadAssetAtPath<Texture2D>(root + "/" + rel);
                Material built = BuildMaterial(m, tex, report);
                if (built != null) SaveMaterial(built, root + "/Materials/" + m.target + ".mat", owned, options, report);
            }

            // 3. fur (separate file)
            if (manifest.fur.parts.Length > 0 || manifest.fur.required)
            {
                bool handled = false;
                ImportFur(manifest, exportDir, root, owned, options, report, ref handled);
                if (!handled) report.Error("fur_module_missing", "fur", "The manifest carries fur data but WardrobeBridgeFur.cs is not in the project. Fur is NOT silently dropped: install the file and re-import.");
            }

            SaveState(root, owned);
            AssetDatabase.SaveAssets();
            AssetDatabase.Refresh();
        }

        // ------------------------------------------------------------------ paths and ownership
        public static string FullPath(string assetPath) { return Path.Combine(Directory.GetParent(Application.dataPath).FullName, assetPath); }

        public static bool IsSafeRelative(string rel)
        {
            if (string.IsNullOrEmpty(rel) || rel.Length > 180 || rel.StartsWith("/") || rel.Contains("\\") || rel.Contains(":")) return false;
            foreach (string segment in rel.Split('/'))
                if (segment == "." || segment == ".." || segment.EndsWith(".") || !SafeSegment.IsMatch(segment)) return false;
            return true;
        }

        static string ResolveRoot(string targetParent, string exportName, WbReport report)
        {
            string parent = (targetParent ?? "").Replace('\\', '/').TrimEnd('/');
            bool ok = parent == "Assets" || parent.StartsWith("Assets/");
            foreach (string segment in parent.Split('/')) if (segment == "" || segment == "." || segment == "..") ok = false;
            if (!ok) { report.Error("target_folder", "import", "Target folder must be 'Assets' or below it, without '..': " + targetParent); return null; }
            if (!SafeName.IsMatch(exportName ?? "")) { report.Error("export_name", "manifest", "Unsafe export_name in manifest."); return null; }
            return parent + "/" + exportName;
        }

        public static HashSet<string> LoadState(string root)
        {
            var owned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string path = FullPath(root + "/" + StateFile);
            if (File.Exists(path))
            {
                var state = JsonUtility.FromJson<WbState>(File.ReadAllText(path, Encoding.UTF8));
                if (state != null && state.files != null) foreach (string f in state.files) owned.Add(f);
            }
            return owned;
        }

        public static void SaveState(string root, HashSet<string> owned)
        {
            var state = new WbState();
            state.files.AddRange(owned);
            state.files.Sort(StringComparer.Ordinal);
            File.WriteAllText(FullPath(root + "/" + StateFile), JsonUtility.ToJson(state, true), new UTF8Encoding(false));
        }

        /// A file may be (over)written only if it does not exist yet, or a previous import created it.
        public static bool MayWrite(string assetPath, HashSet<string> owned, WbOptions options, WbReport report, string scope)
        {
            if (!File.Exists(FullPath(assetPath)) || owned.Contains(assetPath) || options.overwrite) return true;
            report.Error("name_collision", scope, assetPath + " already exists and was not created by Wardrobe Bridge. Choose another target folder or pass -wbOverwrite.");
            return false;
        }

        public static bool CopyOwned(string source, string assetPath, string sha256, HashSet<string> owned, WbOptions options, WbReport report, string scope)
        {
            if (!File.Exists(source)) { report.Error("file_missing", scope, "Listed in the manifest but missing in the export folder."); return false; }
            if (!MayWrite(assetPath, owned, options, report, scope)) return false;
            byte[] data = File.ReadAllBytes(source);
            if (sha256 != null)
            {
                using (var sha = SHA256.Create())
                {
                    string actual = BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
                    if (actual != sha256) { report.Error("hash_mismatch", scope, "File content differs from the manifest (stale or corrupted export)."); return false; }
                }
            }
            string full = FullPath(assetPath);
            Directory.CreateDirectory(Path.GetDirectoryName(full));
            bool same = File.Exists(full) && new FileInfo(full).Length == data.Length && BytesEqual(File.ReadAllBytes(full), data);
            if (!same) File.WriteAllBytes(full, data);
            owned.Add(assetPath);
            report.assets.Add(assetPath);
            return true;
        }

        static bool BytesEqual(byte[] a, byte[] b)
        {
            if (a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
            return true;
        }

        // ------------------------------------------------------------------ textures
        public static void ConfigureTexture(WbTexture t, string assetPath, WbReport report)
        {
            string scope = "texture:" + t.path;
            var importer = AssetImporter.GetAtPath(assetPath) as TextureImporter;
            if (importer == null) { report.Error("not_a_texture", scope, "Unity did not import this file as a texture."); return; }
            bool normal = t.intent == "normal_tangent";
            importer.textureType = normal ? TextureImporterType.NormalMap : TextureImporterType.Default;
            if (!normal) importer.sRGBTexture = t.intent == "color_srgb";
            importer.alphaSource = TextureImporterAlphaSource.FromInput;
            importer.alphaIsTransparency = false;          // would repaint RGB under transparent texels
            importer.mipmapEnabled = true;
            importer.streamingMipmaps = true;              // required by the VRChat SDK
            importer.mipmapFilter = t.intent == "color_srgb" ? TextureImporterMipFilter.KaiserFilter : TextureImporterMipFilter.BoxFilter;
            importer.npotScale = TextureImporterNPOTScale.None;
            importer.isReadable = false;
            importer.wrapMode = t.wrap == "clamp" ? TextureWrapMode.Clamp : TextureWrapMode.Repeat;
            importer.filterMode = FilterMode.Trilinear;
            importer.anisoLevel = Mathf.Clamp(t.aniso_level <= 0 ? 8 : t.aniso_level, 1, 16);
            int need = Mathf.Max(t.width, t.height);
            if (need > 16384) report.Warn("unity_size_limit", scope, "Source is " + t.width + "x" + t.height + "; Unity caps textures at 16384.");
            if (t.max_size > 0 && t.max_size < need) { need = t.max_size; report.Warn("explicit_reduction", scope, "Reduced to " + t.max_size + " by explicit max_size in the export config."); }
            int size = 32;
            while (size < need && size < 16384) size *= 2;
            importer.maxTextureSize = size;                 // Unity's default of 2048 is what blurred the print before
            importer.textureCompression = t.compression == "none" ? TextureImporterCompression.Uncompressed
                : t.compression == "normal" ? TextureImporterCompression.Compressed : TextureImporterCompression.CompressedHQ;
            var standalone = importer.GetPlatformTextureSettings("Standalone");
            if (standalone.overridden) { standalone.overridden = false; importer.SetPlatformTextureSettings(standalone); }
            importer.SaveAndReimport();

            var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
            if (texture == null) { report.Error("texture_load", scope, "Texture failed to import."); return; }
            int expectW = t.width, expectH = t.height, longest = Mathf.Max(t.width, t.height);
            if (longest > size) { expectW = Mathf.Max(1, t.width * size / longest); expectH = Mathf.Max(1, t.height * size / longest); }
            if (texture.width != expectW || texture.height != expectH)
                report.Error("texture_size", scope, "Imported at " + texture.width + "x" + texture.height + " but " + expectW + "x" + expectH + " was expected (a preset or postprocessor changed the import).");
            else
                report.Info("texture_ok", scope, texture.width + "x" + texture.height + " " + t.intent + " " + texture.format + (t.bit_depth > 8 ? " (source is " + t.bit_depth + "-bit; file kept byte-identical, GPU format is 8-bit)" : ""));
        }

        // ------------------------------------------------------------------ materials
        static Material BuildMaterial(WbMaterial m, Func<string, Texture2D> tex, WbReport report)
        {
            string scope = "material:" + m.target;
            if (m.graph_status != "ok") report.Warn("graph_" + m.graph_status, scope, "The Blender graph was not fully transferable; see exporter issues for what is still missing.");
            if (m.shader_profile == "template") return BuildFromTemplate(m, tex, report);
            bool textile = m.shader_profile == "textile_print";
            Shader shader = Shader.Find(textile ? TextileShader : "Standard");
            if (shader == null) { report.Error("shader_missing", scope, "Shader '" + (textile ? TextileShader : "Standard") + "' was not found in the project."); return null; }
            var mat = new Material(shader) { name = m.target };
            float[] f = m.base_color_factor != null && m.base_color_factor.Length >= 4 ? m.base_color_factor : new[] { 1f, 1f, 1f, 1f };
            mat.SetColor("_Color", new Color(f[0], f[1], f[2], f[3]));
            Texture2D albedo = tex(m.base_color), normal = tex(m.normal), ms = tex(m.metallic_smoothness);
            if (albedo != null) mat.SetTexture("_MainTex", albedo);
            else if (!string.IsNullOrEmpty(m.base_color)) report.Error("texture_unbound", scope, "Base colour texture was not imported.");
            if (normal != null)
            {
                mat.SetTexture("_BumpMap", normal);
                mat.SetFloat("_BumpScale", m.normal_strength);
                mat.EnableKeyword(textile ? "_WB_NORMALMAP" : "_NORMALMAP");
                if (textile) mat.SetFloat("_WbNormal", 1f);
            }
            if (ms != null) mat.SetTexture("_MetallicGlossMap", ms);
            string mode = m.alpha_mode;
            if (textile)
            {
                // With a packed map the two floats are scales (1); without one they are the absolute values.
                mat.SetFloat("_Metallic", m.metallic_factor);
                mat.SetFloat("_Glossiness", m.smoothness_factor);
                mat.SetFloat("_Cull", m.double_sided ? 0f : 2f);
                Texture2D opacity = tex(m.opacity);
                if (opacity != null) { mat.SetTexture("_OpacityTex", opacity); mat.SetFloat("_WbOpacityTex", 1f); mat.EnableKeyword("_WB_OPACITYTEX"); }
                if (mode == "fade") { report.Warn("fade_as_coverage", scope, "textile_print has no blended pass; 'fade' is rendered as alpha-to-coverage."); mode = "coverage"; }
                if (mode == "cutout") { mat.SetFloat("_WbCutout", 1f); mat.EnableKeyword("_WB_CUTOUT"); mat.SetFloat("_Cutoff", m.alpha_cutoff); }
                if (mode == "coverage") { mat.SetFloat("_AlphaToMask", 1f); mat.SetFloat("_WbCutout", 1f); mat.EnableKeyword("_WB_CUTOUT"); mat.SetFloat("_Cutoff", 0.02f); }
                if (mode != "opaque") { mat.renderQueue = 2450; mat.SetOverrideTag("RenderType", "TransparentCutout"); }
                BindPrint(m, mat, tex, report);
            }
            else
            {
                if (ms != null) { mat.EnableKeyword("_METALLICGLOSSMAP"); mat.SetFloat("_GlossMapScale", m.smoothness_factor); }
                else { mat.SetFloat("_Metallic", m.metallic_factor); mat.SetFloat("_Glossiness", m.smoothness_factor); }
                mat.SetFloat("_SmoothnessTextureChannel", 0f);
                if (!m.specular_highlights) { mat.SetFloat("_SpecularHighlights", 0f); mat.EnableKeyword("_SPECULARHIGHLIGHTS_OFF"); }
                if (!m.reflections) { mat.SetFloat("_GlossyReflections", 0f); mat.EnableKeyword("_GLOSSYREFLECTIONS_OFF"); }
                if (mode == "coverage") { report.Warn("coverage_as_cutout", scope, "Standard has no alpha-to-coverage; 'coverage' is rendered as cutout. Use textile_print for coverage."); mode = "cutout"; }
                SetStandardMode(mat, mode, m.alpha_cutoff);
                foreach (var p in m.prints ?? new WbPrint[0])
                    report.Info("print_baked", scope + "/print:" + p.name, "Ink sheen is baked into the metallic/smoothness map (coverage " + (p.ink_coverage * 100f).ToString("0.0") + "% of the region).");
            }
            return mat;
        }

        static void BindPrint(WbMaterial m, Material mat, Func<string, Texture2D> tex, WbReport report)
        {
            if (m.prints == null || m.prints.Length == 0) return;
            var p = m.prints[0];
            string scope = "material:" + m.target + "/print:" + p.name;
            if (m.prints.Length > 1) report.Warn("print_layers", scope, "textile_print has one localized print layer; only the first print gets independent sheen, the others keep the authored maps.");
            Texture2D mask = tex(p.ink_mask);
            if (mask == null) { report.Error("ink_mask_missing", scope, "Ink mask texture was not imported."); return; }
            mat.SetTexture("_InkMask", mask);
            mat.SetVector("_PrintRect", new Vector4(p.u_min, p.v_min, p.u_max, p.v_max));
            mat.SetFloat("_InkSheenOverride", p.sheen_mode == "explicit" ? 1f : 0f);
            mat.SetFloat("_InkSheen", p.sheen_strength);
            mat.SetFloat("_InkSpecTint", p.sheen_tint);
            mat.SetFloat("_InkSmoothnessScale", p.ink_smoothness_scale);
            mat.SetFloat("_InkSmoothnessMax", p.ink_smoothness_max);
            mat.SetFloat("_InkDiffuseKeep", p.ink_diffuse_keep);
            mat.SetFloat("_WbPrint", 1f);
            mat.EnableKeyword("_WB_PRINT");
        }

        static void SetStandardMode(Material mat, string mode, float cutoff)
        {
            bool cut = mode == "cutout", fade = mode == "fade";
            mat.SetFloat("_Mode", cut ? 1f : fade ? 2f : 0f);
            mat.SetOverrideTag("RenderType", cut ? "TransparentCutout" : fade ? "Transparent" : "");
            mat.SetInt("_SrcBlend", (int)(fade ? UnityEngine.Rendering.BlendMode.SrcAlpha : UnityEngine.Rendering.BlendMode.One));
            mat.SetInt("_DstBlend", (int)(fade ? UnityEngine.Rendering.BlendMode.OneMinusSrcAlpha : UnityEngine.Rendering.BlendMode.Zero));
            mat.SetInt("_ZWrite", fade ? 0 : 1);
            mat.SetFloat("_Cutoff", cutoff);
            if (cut) mat.EnableKeyword("_ALPHATEST_ON"); else mat.DisableKeyword("_ALPHATEST_ON");
            if (fade) mat.EnableKeyword("_ALPHABLEND_ON"); else mat.DisableKeyword("_ALPHABLEND_ON");
            mat.DisableKeyword("_ALPHAPREMULTIPLY_ON");
            mat.renderQueue = cut ? 2450 : fade ? 3000 : -1;
        }

        /// Clone an existing project material and bind exported maps to declared property names.
        static Material BuildFromTemplate(WbMaterial m, Func<string, Texture2D> tex, WbReport report)
        {
            string scope = "material:" + m.target;
            var template = AssetDatabase.LoadAssetAtPath<Material>(m.template_material);
            if (template == null) { report.Error("template_missing", scope, "Template material not found: " + m.template_material); return null; }
            var mat = new Material(template) { name = m.target };
            var p = m.prints != null && m.prints.Length > 0 ? m.prints[0] : null;
            foreach (var b in m.bindings ?? new WbBinding[0])
            {
                if (!mat.HasProperty(b.property)) { report.Warn("template_property", scope, "Template shader has no property '" + b.property + "' (role " + b.role + ")."); continue; }
                if (b.role == "print_rect" && p != null) { mat.SetVector(b.property, new Vector4(p.u_min, p.v_min, p.u_max, p.v_max)); continue; }
                if (b.role == "print_st" && p != null)
                {
                    float w = Mathf.Max(1e-6f, p.u_max - p.u_min), h = Mathf.Max(1e-6f, p.v_max - p.v_min);
                    mat.SetTextureScale(b.property, new Vector2(1f / w, 1f / h));
                    mat.SetTextureOffset(b.property, new Vector2(-p.u_min / w, -p.v_min / h));
                    continue;
                }
                string rel = b.role == "base_color" ? m.base_color : b.role == "normal" ? m.normal
                    : b.role == "metallic_smoothness" ? m.metallic_smoothness : b.role == "opacity" ? m.opacity
                    : b.role == "ink_mask" && p != null ? p.ink_mask : null;
                if (rel == null) foreach (var s in m.slots ?? new WbSlot[0]) if (s.role == b.role) rel = s.texture;
                Texture2D texture = tex(rel);
                if (texture == null) { report.Warn("template_binding", scope, "No imported texture for role '" + b.role + "'; property '" + b.property + "' keeps the template value."); continue; }
                mat.SetTexture(b.property, texture);
            }
            foreach (var f in m.set_floats ?? new WbFloat[0])
            {
                if (mat.HasProperty(f.name)) mat.SetFloat(f.name, f.value);
                else report.Warn("template_property", scope, "Template shader has no property '" + f.name + "'.");
            }
            foreach (string keyword in m.keywords ?? new string[0]) mat.EnableKeyword(keyword);
            return mat;
        }

        /// Create the asset, or update it in place so its GUID (and every reference to it) survives a re-import.
        public static Material SaveMaterial(Material built, string assetPath, HashSet<string> owned, WbOptions options, WbReport report)
        {
            string scope = "material:" + built.name;
            if (!MayWrite(assetPath, owned, options, report, scope)) { UnityEngine.Object.DestroyImmediate(built); return null; }
            var existing = AssetDatabase.LoadAssetAtPath<Material>(assetPath);
            if (existing != null && options.keepMaterials)
            {
                report.Info("material_kept", scope, "Existing material kept (-wbKeepMaterials).");
                UnityEngine.Object.DestroyImmediate(built);
                owned.Add(assetPath);
                return existing;
            }
            string name = built.name;
            if (existing != null)
            {
                EditorUtility.CopySerialized(built, existing);
                existing.name = name;
                EditorUtility.SetDirty(existing);
                UnityEngine.Object.DestroyImmediate(built);
                built = existing;
            }
            else AssetDatabase.CreateAsset(built, assetPath);
            owned.Add(assetPath);
            report.assets.Add(assetPath);
            report.Info("material_written", scope, assetPath + " (" + built.shader.name + ")");
            return built;
        }
    }
}
