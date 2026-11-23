using System;
using System.Linq;
using Meta.XR.MRUtilityKit;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

public static class StationPlacementSetup
{
    private const string ScenePath = "Assets/Scenes/MRScene.unity";
    private const string Folder = "Assets/5_FOR_MR/Prefabs/Placement";
    private const string PreviewPath = Folder + "/StationPlacementPreview.prefab";
    private const string SinglePreviewPath = Folder + "/StationPlacementPreviewOne.prefab";

    public static void SetupAndValidate()
    {
        Setup();
        StationPlacementChecks.Run();
    }

    [MenuItem("Tools/Walcarka/Set up manual placement")]
    public static void Setup()
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play Mode first.");
        var scene = SceneManager.GetActiveScene();
        if (scene.path != ScenePath) scene = EditorSceneManager.OpenScene(ScenePath);
        var placer = UnityEngine.Object.FindFirstObjectByType<StationQrPlacer>();
        if (placer == null) throw new InvalidOperationException("Missing StationQrPlacer.");
        var settings = new SerializedObject(placer);
        var station = (Transform)settings.FindProperty("stationRoot").objectReferenceValue;
        var reference = (Transform)settings.FindProperty("reference").objectReferenceValue;
        if (station == null || reference == null || !reference.IsChildOf(station))
            throw new InvalidOperationException("Assign the station and its placement reference first.");
        var head = FindTransform("CenterEyeAnchor");
        var controller = FindTransform("LeftControllerAnchor");
        if (!AssetDatabase.IsValidFolder(Folder)) AssetDatabase.CreateFolder("Assets/5_FOR_MR/Prefabs", "Placement");
        var stationPanels = station.GetComponentsInChildren<StationPanelNavigator>(true);
        var preview = (Transform)settings.FindProperty("placementPreview").objectReferenceValue;
        string previewPath = stationPanels.Length == 1 && AssetDatabase.LoadAssetAtPath<GameObject>(SinglePreviewPath) != null
            ? SinglePreviewPath : PreviewPath;
        var previewAsset = AssetDatabase.LoadAssetAtPath<GameObject>(previewPath);
        if (preview == null)
        {
            var existing = scene.GetRootGameObjects().FirstOrDefault(go =>
                PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(go) == previewPath);
            if (existing != null) preview = existing.transform;
        }
        if (preview == null && previewAsset == null)
        {
            var previewMaterial = GetMaterial("PlacementPreview", new Color(0.05f, 0.85f, 1f, 0.28f), true);
            var authored = new GameObject("StationPlacementPreview");
            var marker = Cube("CenterMarker", authored.transform, previewMaterial,
                station.InverseTransformPoint(reference.position), Vector3.one * 0.08f);
            marker.transform.localRotation = Quaternion.identity;
            foreach (var panel in stationPanels)
            {
                var panelSettings = new SerializedObject(panel);
                var content = (Transform)panelSettings.FindProperty("contentRoot").objectReferenceValue;
                var size = panelSettings.FindProperty("contentSize").vector2Value;
                var placeholder = Cube(panel.name.Contains("Left") ? "LeftPanelPreview" : "RightPanelPreview",
                    authored.transform, previewMaterial, station.InverseTransformPoint(content.position), new Vector3(size.x, size.y, 0.012f));
                placeholder.transform.localRotation = Quaternion.Inverse(station.rotation) * panel.transform.rotation;
            }
            authored.SetActive(false);
            previewAsset = PrefabUtility.SaveAsPrefabAsset(authored, previewPath);
            UnityEngine.Object.DestroyImmediate(authored);
        }
        if (preview == null) preview = ((GameObject)PrefabUtility.InstantiatePrefab(previewAsset, scene)).transform;
        if (preview.parent != null || preview == station || placer.transform.IsChildOf(preview))
            throw new InvalidOperationException("The preview must be an independent scene-root object.");
        preview.SetPositionAndRotation(station.position, station.rotation);
        preview.gameObject.SetActive(false);

        var controls = head.Find("PlacementControls");
        if (controls != null) UnityEngine.Object.DestroyImmediate(controls.gameObject);
        settings.FindProperty("placementMode").enumValueIndex = (int)StationQrPlacer.PlacementMode.Auto;
        settings.FindProperty("controllerOrigin").objectReferenceValue = controller;
        settings.FindProperty("head").objectReferenceValue = head;
        settings.FindProperty("placementPreview").objectReferenceValue = preview;
        settings.FindProperty("manualFacingYawOffset").floatValue = stationPanels.Length == 1
            ? 180f - (Quaternion.Inverse(station.rotation) * stationPanels[0].transform.rotation).eulerAngles.y
            : -90f;
        settings.ApplyModifiedPropertiesWithoutUndo();
        var mruk = UnityEngine.Object.FindFirstObjectByType<MRUK>();
        if (mruk != null)
        {
            var configuration = mruk.SceneSettings.TrackerConfiguration;
            configuration.QRCodeTrackingEnabled = false;
            mruk.SceneSettings.TrackerConfiguration = configuration;
            EditorUtility.SetDirty(mruk);
        }
        EditorSceneManager.MarkSceneDirty(scene);
        EditorSceneManager.SaveScene(scene);
        AssetDatabase.SaveAssets();
        Debug.Log("[StationPlacementSetup] Auto mode, preview and controller references saved. X: Manual; Y: QR. No placement UI.");
    }

    private static Transform FindTransform(string name)
    {
        return UnityEngine.Object.FindObjectsByType<Transform>(FindObjectsInactive.Include, FindObjectsSortMode.None)
            .Single(t => t.name == name);
    }

    private static GameObject Cube(string name, Transform parent, Material material, Vector3 position, Vector3 scale)
    {
        var cube = GameObject.CreatePrimitive(PrimitiveType.Cube);
        cube.name = name;
        cube.transform.SetParent(parent, false);
        cube.transform.localPosition = position;
        cube.transform.localScale = scale;
        UnityEngine.Object.DestroyImmediate(cube.GetComponent<Collider>());
        var renderer = cube.GetComponent<MeshRenderer>();
        renderer.sharedMaterial = material;
        renderer.shadowCastingMode = ShadowCastingMode.Off;
        renderer.receiveShadows = false;
        return cube;
    }

    private static Material GetMaterial(string name, Color color, bool transparent)
    {
        string path = Folder + "/" + name + ".mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (material != null) return material;
        material = new Material(Shader.Find("Universal Render Pipeline/Unlit"));
        material.name = name;
        material.SetColor("_BaseColor", color);
        material.SetFloat("_Cull", (float)CullMode.Off);
        if (transparent)
        {
            material.SetFloat("_Surface", 1f);
            material.SetFloat("_Blend", 0f);
            material.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
            material.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
            material.SetFloat("_ZWrite", 0f);
            material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            material.SetOverrideTag("RenderType", "Transparent");
            material.renderQueue = (int)RenderQueue.Transparent;
            material.SetShaderPassEnabled("ShadowCaster", false);
        }
        AssetDatabase.CreateAsset(material, path);
        return material;
    }
}
