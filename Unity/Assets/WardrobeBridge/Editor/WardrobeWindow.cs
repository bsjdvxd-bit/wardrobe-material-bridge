using System;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace WardrobeBridge
{
    public sealed class WardrobeWindow : EditorWindow
    {
        [SerializeField] Renderer garment;
        [SerializeField] Light referenceLight;
        [SerializeField] int samples = 64;
        [SerializeField] Material[] imported = Array.Empty<Material>();
        [SerializeField] Material material;
        int slot;
        Vector2 scroll;
        bool shadowsOpen, advanced;
        string status;
        MessageType statusType;

        [MenuItem("Tools/Wardrobe Bridge/Material Review")]
        public static void Open()
        {
            var panel = GetWindow<WardrobeWindow>("Wardrobe Bridge");
            panel.minSize = new Vector2(360, 320);
            panel.Show();
        }

        void OnEnable()
        {
            if (!referenceLight) referenceLight = RenderSettings.sun;
            if (!referenceLight)
            {
                var lights = FindObjectsOfType<Light>().Where(l => l.type == LightType.Directional && l.isActiveAndEnabled).ToArray();
                if (lights.Length == 1) referenceLight = lights[0];
            }
            if (!garment && Selection.activeGameObject) garment = Selection.activeGameObject.GetComponent<Renderer>();
        }

        void OnGUI()
        {
            scroll = EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.LabelField("1　匯入 Blender 材質", EditorStyles.boldLabel);
            if (GUILayout.Button("選擇 wardrobe_manifest.json…"))
            {
                var report = WardrobeBridgeImporter.ChooseImport();
                if (report != null)
                {
                    imported = report.errors == 0 ? report.assets.Where(path => path.EndsWith(".mat", StringComparison.OrdinalIgnoreCase))
                        .Select(AssetDatabase.LoadAssetAtPath<Material>).Where(m => m).Distinct().ToArray() : Array.Empty<Material>();
                    material = imported.Length == 1 ? imported[0] : null;
                    status = report.errors > 0 ? "請查看匯入報告。" : "材質已匯入，接著選擇場景中的衣服。";
                    statusType = report.errors > 0 ? MessageType.Error : MessageType.Info;
                }
            }
            EditorGUILayout.Space();
            EditorGUILayout.LabelField("2　套用到衣服", EditorStyles.boldLabel);
            EditorGUILayout.HelpBox("將 Hierarchy 裡有 Mesh Renderer 或 Skinned Mesh Renderer 的衣服拖到下方。", MessageType.None);
            var selected = (Renderer)EditorGUILayout.ObjectField("場景中的衣服", garment, typeof(Renderer), true);
            if (selected != garment) { garment = selected; slot = 0; }
            if (garment && !EditorUtility.IsPersistent(garment)) DrawMaterials();
            EditorGUILayout.Space();
            shadowsOpen = EditorGUILayout.Foldout(shadowsOpen, "選用　改善近拍的布摺陰影", true);
            if (shadowsOpen) DrawShadows();
            if (!string.IsNullOrEmpty(status)) EditorGUILayout.HelpBox(status, statusType);
            EditorGUILayout.EndScrollView();
        }

        void DrawMaterials()
        {
            var slots = garment.sharedMaterials;
            if (slots.Length == 0)
            {
                EditorGUILayout.HelpBox("這個物件沒有材質欄，請選衣服的網格子物件。", MessageType.Info);
                return;
            }
            slot = EditorGUILayout.Popup("替換哪個材質欄", Mathf.Clamp(slot, 0, slots.Length - 1),
                slots.Select((m, i) => (i + 1) + "　" + (m ? m.name : "空白")).ToArray());
            if (imported.Length > 1)
            {
                var labels = new[] { "選擇材質…" }.Concat(imported.Select(m => m ? m.name : "遺失")).ToArray();
                int current = material ? Array.IndexOf(imported, material) + 1 : 0;
                int next = EditorGUILayout.Popup("本次匯入結果", current, labels);
                if (next != current) material = next == 0 ? null : imported[next - 1];
            }
            material = (Material)EditorGUILayout.ObjectField("要套用的材質", material, typeof(Material), false);
            using (new EditorGUI.DisabledScope(!material || material == slots[slot] || EditorApplication.isPlayingOrWillChangePlaymode))
                if (GUILayout.Button("套用到這個材質欄"))
                {
                    AssignMaterial(garment, slot, material);
                    status = "已套用 " + material.name + "。可在 Scene 查看，Ctrl+Z 可還原。";
                    statusType = MessageType.Info;
                }
        }

        internal static void AssignMaterial(Renderer target, int index, Material replacement)
        {
            if (!target || EditorUtility.IsPersistent(target) || !replacement) throw new ArgumentException("請選場景衣服與材質。");
            var slots = target.sharedMaterials;
            if (index < 0 || index >= slots.Length) throw new ArgumentOutOfRangeException(nameof(index));
            Undo.RecordObject(target, "Apply garment material");
            slots[index] = replacement;
            target.sharedMaterials = slots;
            PrefabUtility.RecordPrefabInstancePropertyModifications(target);
            UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(target.gameObject.scene);
            SceneView.RepaintAll();
        }

        void DrawShadows()
        {
            EditorGUILayout.HelpBox("適合固定姿勢的淺色布料。投影邊緣太糊可調整主燈（整盞燈都會受影響）；摺痕裡太黑可產生陰影副本。兩項都可復原。", MessageType.Info);
            referenceLight = (Light)EditorGUILayout.ObjectField("主方向光", referenceLight, typeof(Light), true);
            using (new EditorGUI.DisabledScope(!referenceLight || referenceLight.type != LightType.Directional || EditorUtility.IsPersistent(referenceLight) || EditorApplication.isPlayingOrWillChangePlaymode))
                if (GUILayout.Button("套用服裝近拍陰影設定（此燈）"))
                {
                    SetCloseupShadows(referenceLight);
                    status = "已設定此燈的硬陰影、4096 解析度、Bias 0.015、Normal Bias 0.05。會影響同燈照明的物件，Ctrl+Z 可還原。";
                    statusType = MessageType.Info;
                }
            advanced = EditorGUILayout.Foldout(advanced, "進階取樣設定", true);
            if (advanced) samples = EditorGUILayout.IntPopup("每面取樣數", samples, new[] {"32", "64", "128"}, new[] {32, 64, 128});
            string reason = FoldLighting.Check(garment, referenceLight);
            if (reason != null) EditorGUILayout.HelpBox(reason, MessageType.Info);
            using (new EditorGUI.DisabledScope(reason != null || EditorApplication.isPlayingOrWillChangePlaymode))
                if (GUILayout.Button("產生並套用陰影副本…")) Generate();
        }

        public static void SetCloseupShadows(Light light)
        {
            if (!light || light.type != LightType.Directional || EditorUtility.IsPersistent(light))
                throw new ArgumentException("請選取場景中的方向光。");
            Undo.RecordObject(light, "Apply garment close-up shadows");
            light.shadows = LightShadows.Hard;
            light.shadowCustomResolution = 4096;
            light.shadowBias = .015f;
            light.shadowNormalBias = .05f;
            PrefabUtility.RecordPrefabInstancePropertyModifications(light);
            UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(light.gameObject.scene);
            SceneView.RepaintAll();
        }

        void Generate()
        {
            string path = EditorUtility.SaveFilePanelInProject("儲存布摺陰影副本", "GarmentFoldLighting", "asset", "選擇一個新的檔名");
            if (string.IsNullOrEmpty(path)) return;
            try
            {
                var mesh = FoldLighting.Apply(garment, referenceLight, samples, path);
                EditorGUIUtility.PingObject(mesh);
                status = "已套用 " + path + "。Ctrl+Z 可還原場景綁定。";
                statusType = MessageType.Info;
                SceneView.RepaintAll();
            }
            catch (OperationCanceledException) { status = "已取消取樣。"; statusType = MessageType.Info; }
            catch (Exception e) { status = e.Message; statusType = MessageType.Error; }
        }
    }
}
