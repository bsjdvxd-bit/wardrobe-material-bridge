using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace WardrobeBridge
{
    // Fixed-pose diffuse interreflection from the selected garment under a directional light.
    public static class FoldLighting
    {
        public static string Check(Renderer garment, Light light)
        {
            if (!garment || EditorUtility.IsPersistent(garment)) return "請選取場景中的服裝 Renderer。";
            if (!light || light.type != LightType.Directional || EditorUtility.IsPersistent(light))
                return "請選取場景中的 Directional Light。";
            if (GraphicsSettings.currentRenderPipeline) return "此工具需要 Built-in Render Pipeline。";
            var mesh = SourceMesh(garment);
            if (!mesh || !mesh.isReadable) return "需要可讀取的 Mesh。請檢查模型 Import Settings 的 Read/Write。";
            var materials = garment.sharedMaterials;
            if (materials.Length != mesh.subMeshCount || materials.Length == 0) return "材質欄位與子網格數必須相符。";
            foreach (var mat in materials)
                if (!mat || !mat.shader || mat.shader.name != WardrobeBridgeImporter.TextileShader ||
                    mat.IsKeywordEnabled("_WB_CUTOUT"))
                    return "目前支援全部欄位使用 TextilePrint 的不透明服裝。";
            if (mesh.HasVertexAttribute(VertexAttribute.TexCoord3) && !IsOurBake(mesh, materials))
                return "這件服裝已使用 UV4。請保留原資料，改用有空白 UV4 的網格。";
            if (!mesh.HasVertexAttribute(VertexAttribute.Normal)) return "網格需要頂點法線。";
            for (int i = 0; i < mesh.subMeshCount; ++i)
                if (mesh.GetTopology(i) != MeshTopology.Triangles) return "目前僅支援三角面網格。";
            return null;
        }

        static Mesh SourceMesh(Renderer r)
        {
            if (r is SkinnedMeshRenderer skinned) return skinned.sharedMesh;
            return r is MeshRenderer ? r.GetComponent<MeshFilter>()?.sharedMesh : null;
        }

        static bool IsOurBake(Mesh mesh, Material[] materials)
        {
            string path = AssetDatabase.GetAssetPath(mesh);
            if (string.IsNullOrEmpty(path)) return false;
            foreach (var mat in materials)
                if (AssetDatabase.GetAssetPath(mat) != path || !mat.IsKeywordEnabled("_WB_FOLD_BOUNCE")) return false;
            return true;
        }

        public static Mesh Apply(Renderer garment, Light light, int samples, string newAssetPath)
        {
            var issue = Check(garment, light);
            if (issue != null) throw new ArgumentException(issue);
            if (samples < 8 || samples > 256) throw new ArgumentOutOfRangeException(nameof(samples));
            if (string.IsNullOrEmpty(newAssetPath) || !newAssetPath.StartsWith("Assets/", StringComparison.Ordinal) ||
                newAssetPath.Contains("..") || Path.GetExtension(newAssetPath) != ".asset" ||
                !AssetDatabase.IsValidFolder(Path.GetDirectoryName(newAssetPath).Replace('\\','/')) ||
                File.Exists(newAssetPath)) throw new ArgumentException("請在 Assets 下選擇新的 .asset 檔名。");
            var source = SourceMesh(garment);
            var result = Object.Instantiate(source);
            result.name = source.name + " Fold Lighting";
            Mesh posed = null;
            bool created = false;
            var copies = new Dictionary<Material, Material>();
            var originalMaterials = garment.sharedMaterials;
            var meshOwner = (Object)(garment is SkinnedMeshRenderer ? (Component)garment : garment.GetComponent<MeshFilter>());
            bool assigned = false;
            try
            {
                if (garment is SkinnedMeshRenderer skin)
                {
                    posed = new Mesh();
                    skin.BakeMesh(posed);
                }
                var sun = -light.transform.forward;
                result.SetUVs(3, Sample(posed ? posed : source, garment.localToWorldMatrix, sun, samples));
                AssetDatabase.CreateAsset(result, newAssetPath);
                created = true;
                var bindings = (Material[])originalMaterials.Clone();
                for (int i = 0; i < bindings.Length; ++i)
                {
                    if (!copies.TryGetValue(bindings[i], out var clone))
                    {
                        clone = new Material(bindings[i]) { name = bindings[i].name + " Fold Lighting" };
                        copies.Add(bindings[i], clone);
                        clone.EnableKeyword("_WB_FOLD_BOUNCE");
                        clone.SetVector("_WBFoldLight", garment.worldToLocalMatrix.MultiplyVector(sun).normalized);
                        AssetDatabase.AddObjectToAsset(clone, result);
                    }
                    bindings[i] = clone;
                }
                AssetDatabase.SaveAssets();
                if (meshOwner == garment) Undo.RecordObject(garment, "Apply garment fold lighting");
                else Undo.RecordObjects(new[] { meshOwner, garment }, "Apply garment fold lighting");
                assigned = true;
                Assign(garment, result, bindings);
                PrefabUtility.RecordPrefabInstancePropertyModifications(meshOwner);
                PrefabUtility.RecordPrefabInstancePropertyModifications(garment);
                EditorSceneManager.MarkSceneDirty(garment.gameObject.scene);
                return result;
            }
            catch
            {
                if (assigned) Assign(garment, source, originalMaterials);
                if (created) AssetDatabase.DeleteAsset(newAssetPath);
                else Object.DestroyImmediate(result);
                foreach (var copy in copies.Values)
                    if (copy && !EditorUtility.IsPersistent(copy)) Object.DestroyImmediate(copy);
                throw;
            }
            finally
            {
                if (posed) Object.DestroyImmediate(posed);
                if (!Application.isBatchMode) EditorUtility.ClearProgressBar();
            }
        }

        static void Assign(Renderer target, Mesh mesh, Material[] materials)
        {
            if (target is SkinnedMeshRenderer skinned) skinned.sharedMesh = mesh;
            else target.GetComponent<MeshFilter>().sharedMesh = mesh;
            target.sharedMaterials = materials;
        }

        static List<Vector2> Sample(Mesh mesh, Matrix4x4 transform, Vector3 sun, int samples)
        {
            var points = mesh.vertices;
            var normals = mesh.normals;
            var normalMatrix = transform.inverse.transpose;
            for (int i = 0; i < points.Length; ++i)
            {
                points[i] = transform.MultiplyPoint3x4(points[i]);
                normals[i] = normalMatrix.MultiplyVector(normals[i]).normalized;
            }
            var proxyMesh = new Mesh { indexFormat = mesh.indexFormat };
            GameObject proxy = null;
            bool backfaces = Physics.queriesHitBackfaces;
            try
            {
                proxyMesh.vertices = points;
                proxyMesh.triangles = mesh.triangles;
                proxy = new GameObject("Wardrobe Bridge sampling mesh") { hideFlags = HideFlags.HideAndDontSave };
                var collider = proxy.AddComponent<MeshCollider>();
                collider.sharedMesh = proxyMesh;
                Physics.queriesHitBackfaces = true;
                float reach = proxyMesh.bounds.size.magnitude * 1.05f;
                float bias = Mathf.Max(reach * .00015f, .000001f);
                var rays = new Vector3[samples];
                for (int i = 0; i < samples; ++i)
                {
                    float r = Mathf.Sqrt((i + .5f) / samples), angle = i * 2.39996323f;
                    rays[i] = new Vector3(r * Mathf.Cos(angle), r * Mathf.Sin(angle), Mathf.Sqrt(1 - r * r));
                }
                var cache = new Dictionary<(Vector3, Vector3), Vector2>();
                var values = new List<Vector2>(points.Length);
                for (int i = 0; i < points.Length; ++i)
                {
                    if ((i & 1023) == 0 && !Application.isBatchMode &&
                        EditorUtility.DisplayCancelableProgressBar("Wardrobe Bridge", "取樣布摺間接光", (float)i / points.Length))
                        throw new OperationCanceledException();
                    var key = (points[i], normals[i]);
                    if (!cache.TryGetValue(key, out var pair))
                    {
                        pair = new Vector2(Gather(points[i], normals[i], sun, collider, rays, bias, reach),
                                           Gather(points[i], -normals[i], sun, collider, rays, bias, reach));
                        cache.Add(key, pair);
                    }
                    values.Add(pair);
                }
                return values;
            }
            finally
            {
                Physics.queriesHitBackfaces = backfaces;
                if (proxy) Object.DestroyImmediate(proxy);
                Object.DestroyImmediate(proxyMesh);
            }
        }

        static float Gather(Vector3 p, Vector3 n, Vector3 sun, MeshCollider collider, Vector3[] rays, float bias, float reach)
        {
            // Degenerate triangles can have a zero split normal in an evaluated garment.
            if (n.sqrMagnitude < .5f) return 0;
            var t = Vector3.Cross(Mathf.Abs(n.y) < .9f ? Vector3.up : Vector3.right, n).normalized;
            var b = Vector3.Cross(n, t);
            float energy = 0;
            foreach (var h in rays)
            {
                var direction = t * h.x + b * h.y + n * h.z;
                if (!collider.Raycast(new Ray(p + n * bias, direction), out var hit, reach)) continue;
                var facing = Vector3.Dot(hit.normal, direction) < 0 ? hit.normal : -hit.normal;
                float incidence = Vector3.Dot(facing, sun);
                if (incidence > 0 && !collider.Raycast(new Ray(hit.point + facing * bias, sun), out _, reach))
                    energy += incidence;
            }
            // A neutral, light textile acts as the secondary reflector. No texture readback required.
            return .72f * energy / rays.Length;
        }
    }
}
