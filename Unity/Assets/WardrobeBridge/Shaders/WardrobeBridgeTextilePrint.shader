// Wardrobe Bridge textile shader (Unity Built-in RP, forward, PC).
// Metallic-workflow maps in, plus ONE localized print layer whose ink has its own sheen:
// inside _PrintRect the ink mask selects texels that get an independent specular strength,
// tint, smoothness (scale + cap) and optionally keep their diffuse colour, so the lettering
// can shine without bleaching and without changing the cloth around it.
// Coverage: alpha clip and/or alpha-to-coverage (MSAA) with correct shadows; no blended pass.
// Keep _MainTex tiling/offset at (1,1,0,0): the print rect is expressed in mesh UV0.
Shader "WardrobeBridge/TextilePrint"
{
    Properties
    {
        _Color ("Color", Color) = (1,1,1,1)
        _MainTex ("Base Color (RGB) Coverage (A)", 2D) = "white" {}
        _OpacityTex ("Opacity (R), optional separate map", 2D) = "white" {}
        _Cutoff ("Alpha Cutoff", Range(0,1)) = 0.5
        [Normal] _BumpMap ("Normal Map", 2D) = "bump" {}
        _BumpScale ("Normal Scale", Float) = 1
        _MetallicGlossMap ("Metallic (R) Smoothness (A)", 2D) = "white" {}
        _Metallic ("Metallic (scale of map, or value)", Range(0,1)) = 0
        _Glossiness ("Smoothness (scale of map, or value)", Range(0,1)) = 0.5

        [Header(Localized print ink)]
        _InkMask ("Ink Mask (R), covers Print Rect", 2D) = "black" {}
        _PrintRect ("Print UV Rect (uMin, vMin, uMax, vMax)", Vector) = (0,0,1,1)
        _PrintFeather ("Rect Edge Feather (UV)", Range(0.0001,0.05)) = 0.002
        _InkSheenOverride ("Ink Sheen Source (0 authored map, 1 explicit)", Range(0,1)) = 0
        _InkSheen ("Ink Sheen Strength (explicit)", Range(0,1)) = 0.4
        _InkSpecTint ("Ink Specular Tint (0 white, 1 ink colour)", Range(0,1)) = 1
        _InkSmoothnessScale ("Ink Smoothness Scale", Range(0,2)) = 1
        _InkSmoothnessMax ("Ink Smoothness Max", Range(0,1)) = 1
        _InkDiffuseKeep ("Ink Diffuse Keep", Range(0,1)) = 0

        [HideInInspector] _WBFoldLight ("Baked light in object space", Vector) = (0,1,0,0)
        [Header(Rendering)]
        [Enum(UnityEngine.Rendering.CullMode)] _Cull ("Cull", Float) = 2
        [Toggle] _AlphaToMask ("Alpha To Coverage", Float) = 0
        [Toggle(_WB_CUTOUT)] _WbCutout ("Alpha Clip", Float) = 0
        [Toggle(_WB_OPACITYTEX)] _WbOpacityTex ("Use Separate Opacity Map", Float) = 0
        [Toggle(_WB_NORMALMAP)] _WbNormal ("Use Normal Map", Float) = 0
        [Toggle(_WB_PRINT)] _WbPrint ("Use Print Ink Layer", Float) = 0
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" "Queue"="Geometry" }
        LOD 300
        Cull [_Cull]
        AlphaToMask [_AlphaToMask]

        CGPROGRAM
        #pragma surface surf StandardSpecular fullforwardshadows addshadow keepalpha vertex:transferFold
        #pragma target 3.0
        #pragma shader_feature_local _WB_CUTOUT
        #pragma shader_feature_local _WB_OPACITYTEX
        #pragma shader_feature_local _WB_NORMALMAP
        #pragma shader_feature_local _WB_PRINT

        #pragma shader_feature_local _WB_FOLD_BOUNCE
        #include "Lighting.cginc"
        float4 _WBFoldLight;
        sampler2D _MainTex;
        sampler2D _OpacityTex;
        sampler2D _BumpMap;
        sampler2D _MetallicGlossMap;
        sampler2D _InkMask;
        fixed4 _Color;
        float4 _PrintRect;
        half _Cutoff;
        half _BumpScale;
        half _Metallic;
        half _Glossiness;
        half _PrintFeather;
        half _InkSheenOverride;
        half _InkSheen;
        half _InkSpecTint;
        half _InkSmoothnessScale;
        half _InkSmoothnessMax;
        half _InkDiffuseKeep;

        struct Input
        {
            float2 uv_MainTex;
            float facing : VFACE;
            float2 foldIrradiance;
        };

        void transferFold(inout appdata_full v, out Input data)
        {
            UNITY_INITIALIZE_OUTPUT(Input,data);
            data.foldIrradiance = v.texcoord3.xy;
        }

        void surf (Input IN, inout SurfaceOutputStandardSpecular o)
        {
            float2 uv = IN.uv_MainTex;
            fixed4 base = tex2D(_MainTex, uv);
            half3 albedo = base.rgb * _Color.rgb;
            half alpha = 1.0;
            #if defined(_WB_CUTOUT)
                alpha = base.a * _Color.a;
                #if defined(_WB_OPACITYTEX)
                    alpha = tex2D(_OpacityTex, uv).r * _Color.a;
                #endif
                clip(alpha - _Cutoff);
            #endif

            fixed4 packed = tex2D(_MetallicGlossMap, uv);
            half metallic = packed.r * _Metallic;
            half smoothness = packed.a * _Glossiness;

            half ink = 0.0;
            #if defined(_WB_PRINT)
                float2 rectSize = max(_PrintRect.zw - _PrintRect.xy, 1e-5);
                float2 printUV = (uv - _PrintRect.xy) / rectSize;
                float2 edge = min(printUV, 1.0 - printUV) * rectSize;
                half inside = saturate(min(edge.x, edge.y) / _PrintFeather);
                ink = tex2D(_InkMask, printUV).r * inside;
                metallic = lerp(metallic, _InkSheen, ink * _InkSheenOverride);
                smoothness = lerp(smoothness, min(smoothness * _InkSmoothnessScale, _InkSmoothnessMax), ink);
            #endif

            // Metallic workflow expressed as specular so the ink can keep its diffuse colour.
            half3 specBase = lerp(albedo, lerp(half3(1.0, 1.0, 1.0), albedo, _InkSpecTint), ink);
            half3 spec = lerp(unity_ColorSpaceDielectricSpec.rgb, specBase, metallic);
            half keep = ink * _InkDiffuseKeep;
            half3 diffuse = albedo * (unity_ColorSpaceDielectricSpec.a * (1.0 - metallic * (1.0 - keep)));
            // LightingStandardSpecular multiplies albedo by (1 - max(spec)); pre-divide to land on 'diffuse'.
            half specStrength = max(spec.r, max(spec.g, spec.b));
            o.Albedo = diffuse / max(1.0 - specStrength, 0.02);
            o.Specular = spec;
            o.Smoothness = smoothness;
            #if defined(_WB_FOLD_BOUNCE) && !defined(UNITY_PASS_META)
                float3 refLight = normalize(UnityObjectToWorldDir(_WBFoldLight.xyz));
                half match = smoothstep(0.97, 0.999, dot(refLight, _WorldSpaceLightPos0.xyz));
                half bounce = IN.facing > 0 ? IN.foldIrradiance.x : IN.foldIrradiance.y;
                o.Emission = diffuse * bounce * _LightColor0.rgb * match * (1 - _WorldSpaceLightPos0.w);
            #endif
            o.Occlusion = 1.0;
            o.Alpha = alpha;

            half3 normal = half3(0.0, 0.0, 1.0);
            #if defined(_WB_NORMALMAP)
                normal = UnpackNormal(tex2D(_BumpMap, uv));
                normal.xy *= _BumpScale;
                normal = normalize(normal);
            #endif
            normal.z *= IN.facing > 0.0 ? 1.0 : -1.0;   // light the back side of double-sided cloth
            o.Normal = normal;
        }
        ENDCG
    }
    FallBack "Standard"
}
