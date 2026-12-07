using System;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace WardrobeBridge
{
    public static class CottonInkProfile
    {
        const string Menu = "Assets/Wardrobe Bridge/Create printed white cotton";
        [MenuItem(Menu, true)]
        static bool CanCreate() => Selection.activeObject is Material m &&
            m.HasProperty("_InkMask") && m.HasProperty("_PrintRect") && m.GetTexture("_InkMask");

        [MenuItem(Menu)]
        static void CreateSelected() => Selection.activeObject = Create((Material)Selection.activeObject);

        public static Material Create(Material source)
        {
            var shader = Shader.Find("WardrobeBridge/Printed White Cotton");
            if (!shader || !shader.isSupported || ShaderUtil.ShaderHasError(shader))
                throw new InvalidOperationException("Printed White Cotton shader unavailable.");
            var rect = source.GetVector("_PrintRect");
            if (rect.z <= rect.x || rect.w <= rect.y)
                throw new ArgumentException("The material has no valid print UV rectangle.");
            var result = new Material(shader);
            foreach (string property in new[] { "_MainTex", "_BumpMap", "_InkMask" })
            {
                var texture = source.GetTexture(property);
                if (!texture) throw new ArgumentException("Missing input " + property);
                result.SetTexture(property, texture);
            }
            result.SetVector("_PrintRect", rect);
            result.SetTextureScale("_MainTex", source.GetTextureScale("_MainTex"));
            result.SetTextureOffset("_MainTex", source.GetTextureOffset("_MainTex"));
            string folder = Path.GetDirectoryName(AssetDatabase.GetAssetPath(source)).Replace('\\','/');
            string path = AssetDatabase.GenerateUniqueAssetPath(folder + "/" + source.name + " White Cotton.mat");
            AssetDatabase.CreateAsset(result, path);
            AssetDatabase.SaveAssets();
            return result;
        }
    }
}
