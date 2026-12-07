Shader "WardrobeBridge/Printed White Cotton" {
Properties {
    _MainTex ("Cotton atlas", 2D) = "white" {}
    [Normal] _BumpMap ("Weave normals", 2D) = "bump" {}
    _InkMask ("Local ink coverage", 2D) = "black" {}
    _PrintRect ("Ink UV bounds", Vector) = (0,0,1,1)
    _BumpScale ("Weave strength", Range(0,1)) = 0.38
    _Neutralize ("White cotton correction", Range(0,1)) = 0.78
    _InkColor ("Ink color (sRGB values)", Vector) = (0.75,0.35,0.405,1)
    _InkGain ("Ink coverage gain", Range(0,2)) = 1.4
    _InkBlend ("Restore printed color", Range(0,1)) = 1
    _Glint ("Ink sheen", Range(0,2)) = 1
    _Cutoff ("Coverage", Range(0,1)) = 0.5
}
SubShader {
    Tags { "Queue"="AlphaTest" "RenderType"="TransparentCutout" "VRCFallback"="StandardCutout" }
    Cull Off
    CGPROGRAM
    #pragma target 3.0
    #pragma surface surf Cotton fullforwardshadows addshadow alphatest:_Cutoff
    #include "UnityPBSLighting.cginc"
    #include "UnityStandardUtils.cginc"
    sampler2D _MainTex, _BumpMap, _InkMask;
    float4 _PrintRect;
    half4 _InkColor;
    half _BumpScale, _Neutralize, _InkGain, _InkBlend, _Glint;
    struct Input { float2 uv_MainTex; float3 viewDir; };
    inline void LightingCotton_GI(SurfaceOutputStandard s, UnityGIInput data, inout UnityGI gi) {
        LightingStandard_GI(s, data, gi);
    }
    inline half4 LightingCotton(SurfaceOutputStandard s, half3 viewDir, UnityGI gi) {
        half3 n = normalize(s.Normal);
        half ndl = dot(n, gi.light.dir);
        half front = saturate((ndl + .36h) / 1.36h);
        half back = .2h * saturate((.25h - ndl) / 1.25h);
        half ndh = saturate(dot(n, normalize(viewDir + gi.light.dir)));
        half3 light = gi.indirect.diffuse + gi.light.color * (.30h + .63h * max(front, back));
        half inkSheen = .24h * pow(ndh, 22) + .11h * pow(ndh, 65);
        half3 highlights = .012h * pow(ndh, 9) + half3(1,.66,.67) * s.Smoothness * _Glint * inkSheen;
        return half4(s.Albedo * light + gi.light.color * highlights, s.Alpha);
    }
    void surf(Input i, inout SurfaceOutputStandard s) {
        half4 atlas = tex2D(_MainTex, i.uv_MainTex);
        half lum = Luminance(atlas.rgb);
        half chroma = max(atlas.r,max(atlas.g,atlas.b)) - min(atlas.r,min(atlas.g,atlas.b));
        half neutral = smoothstep(.49h,.82h,lum) * (1 - smoothstep(.08h,.25h,chroma));
        half3 paper = half3(.954h,.954h,.956h);
        s.Albedo = lerp(atlas.rgb, paper + .4h * (lum - .89h), neutral * _Neutralize);
        float2 local = (i.uv_MainTex - _PrintRect.xy) / max(_PrintRect.zw - _PrintRect.xy, 1e-6);
        half ink = saturate(tex2D(_InkMask,local).r * _InkGain);
        if (all(local >= 0) && all(local <= 1)) {
            half oldPrint = smoothstep(.003h,.09h,atlas.r-atlas.g);
            half3 clean = lerp(s.Albedo,paper,oldPrint);
            s.Albedo = lerp(s.Albedo, lerp(clean,GammaToLinearSpace(_InkColor.rgb),ink), _InkBlend);
            s.Smoothness = ink;
        }
        s.Occlusion = 1;
        s.Alpha = atlas.a;
        s.Normal = UnpackScaleNormal(tex2D(_BumpMap,i.uv_MainTex), _BumpScale);
        if (dot(s.Normal,i.viewDir)<0) s.Normal = -s.Normal;
    }
    ENDCG
}
Fallback "Transparent/Cutout/Diffuse"
}
