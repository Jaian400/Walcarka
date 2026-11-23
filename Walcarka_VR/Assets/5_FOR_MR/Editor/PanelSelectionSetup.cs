using System;
using System.Linq;
using Oculus.Interaction;
using Oculus.Interaction.Surfaces;
using TMPro;
using UnityEditor;
using UnityEditor.Events;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

public static class PanelSelectionSetup
{
    private const string Folder = "Assets/5_FOR_MR/Prefabs/";
    private const string CheckboxPath = Folder + "Charts/CheckboxMetric.prefab";
    private const string PickerPath = Folder + "Charts/PanelPickPanels.prefab";
    private static readonly string[] ChartFiles =
    {
        "Velocity", "Current", "Torque", "DriveLoad", "OperatingTimeline", "Relationships",
        "RollingForce", "ForceBalance", "RollerPosition", "PositionDifference", "Temperature"
    };
    private static readonly string[] Labels =
    {
        "Prędkość", "Prąd", "Moment obrotowy", "Obciążenie napędu", "Stan pracy", "Zależności",
        "Siła walcowania", "Bilans sił", "Pozycja walców", "Różnica pozycji", "Temperatura"
    };

    [MenuItem("Tools/Walcarka/Set up panel selection prefabs")]
    public static void SetupPrefabs()
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play Mode first.");
        foreach (string chart in ChartFiles)
            if (AssetDatabase.LoadAssetAtPath<GameObject>(Folder + "Charts/Panel" + chart + ".prefab") == null)
                throw new InvalidOperationException("Missing chart prefab: " + chart);
        ConfigureCheckbox();
        ConfigurePicker();
        AssetDatabase.SaveAssets();
        Debug.Log("[PanelSelectionSetup] Picker wired to 11 charts. Assign Checked Material on CheckboxMetric; the unused twelfth checkbox is hidden.");
    }

    private static void ConfigureCheckbox()
    {
        GameObject root = PrefabUtility.LoadPrefabContents(CheckboxPath);
        try
        {
            var checkbox = GetOrAdd<CheckboxMetric>(root);
            Transform check = root.transform.Find("Check");
            if (check == null) throw new InvalidOperationException("CheckboxMetric needs its Check child.");
            var renderer = check.GetComponent<Renderer>();
            var collider = check.GetComponent<Collider>();
            if (renderer == null || collider == null) throw new InvalidOperationException("Check needs a renderer and collider.");
            var settings = new SerializedObject(checkbox);
            settings.FindProperty("boxRenderer").objectReferenceValue = renderer;
            if (settings.FindProperty("uncheckedMaterial").objectReferenceValue == null)
                settings.FindProperty("uncheckedMaterial").objectReferenceValue = renderer.sharedMaterial;
            if (settings.FindProperty("checkedMaterial").objectReferenceValue == null)
                settings.FindProperty("checkedMaterial").objectReferenceValue =
                    AssetDatabase.LoadAssetAtPath<Material>("Assets/5_FOR_MR/Materials/Ok_transparent.mat");
            settings.FindProperty("title").objectReferenceValue = root.GetComponentInChildren<TMP_Text>(true);
            settings.ApplyModifiedPropertiesWithoutUndo();
            var surface = GetOrAdd<ColliderSurface>(check.gameObject);
            var ray = GetOrAdd<RayInteractable>(check.gameObject);
            var events = GetOrAdd<InteractableUnityEventWrapper>(check.gameObject);
            SetReference(surface, "_collider", collider);
            SetReference(ray, "_surface", surface);
            SetReference(events, "_interactableView", ray);
            bool wired = Enumerable.Range(0, events.WhenSelect.GetPersistentEventCount()).Any(i =>
                events.WhenSelect.GetPersistentTarget(i) == checkbox && events.WhenSelect.GetPersistentMethodName(i) == "Toggle");
            if (!wired) UnityEventTools.AddPersistentListener(events.WhenSelect, checkbox.Toggle);
            PrefabUtility.SaveAsPrefabAsset(root, CheckboxPath);
        }
        finally { PrefabUtility.UnloadPrefabContents(root); }
    }

    private static void ConfigurePicker()
    {
        GameObject root = PrefabUtility.LoadPrefabContents(PickerPath);
        try
        {
            var picker = GetOrAdd<PanelPickPanelsController>(root);
            var boxes = root.GetComponentsInChildren<CheckboxMetric>(true)
                .OrderByDescending(box => Mathf.Round(box.transform.localPosition.y * 1000f))
                .ThenBy(box => box.transform.localPosition.x).ToArray();
            if (boxes.Length < ChartFiles.Length) throw new InvalidOperationException("The picker needs at least eleven checkboxes.");
            var settings = new SerializedObject(picker);
            var choices = settings.FindProperty("charts");
            choices.arraySize = ChartFiles.Length;
            for (int i = 0; i < boxes.Length; i++)
            {
                boxes[i].gameObject.SetActive(i < ChartFiles.Length);
                if (i >= ChartFiles.Length) continue;
                var choice = choices.GetArrayElementAtIndex(i);
                choice.FindPropertyRelative("chartId").stringValue = char.ToLowerInvariant(ChartFiles[i][0]) + ChartFiles[i].Substring(1);
                choice.FindPropertyRelative("displayName").stringValue = Labels[i];
                choice.FindPropertyRelative("checkbox").objectReferenceValue = boxes[i];
                choice.FindPropertyRelative("chartPrefab").objectReferenceValue =
                    AssetDatabase.LoadAssetAtPath<GameObject>(Folder + "Charts/Panel" + ChartFiles[i] + ".prefab");
                var title = boxes[i].GetComponentInChildren<TMP_Text>(true);
                if (title != null) title.text = Labels[i];
            }
            settings.FindProperty("selectionCounter").objectReferenceValue =
                root.GetComponentsInChildren<TMP_Text>(true).Single(text => text.name == "Max");
            settings.FindProperty("acceptButton").objectReferenceValue = root.GetComponentInChildren<ButtonCustom>(true);
            settings.FindProperty("chartPanelPrefab").objectReferenceValue =
                AssetDatabase.LoadAssetAtPath<GameObject>(Folder + "StationChartPanel.prefab").GetComponent<StationPanelNavigator>();
            settings.ApplyModifiedPropertiesWithoutUndo();
            PrefabUtility.SaveAsPrefabAsset(root, PickerPath);
        }
        finally { PrefabUtility.UnloadPrefabContents(root); }
    }

    [MenuItem("Tools/Walcarka/Use panel selection station in MRScene")]
    public static void SetupScene()
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play Mode first.");
        if (SceneManager.GetActiveScene().path != "Assets/Scenes/MRScene.unity")
            throw new InvalidOperationException("Open MRScene before running this command.");
        var placer = UnityEngine.Object.FindFirstObjectByType<StationQrPlacer>();
        if (placer == null) throw new InvalidOperationException("Missing StationQrPlacer.");
        var settings = new SerializedObject(placer);
        var previous = (Transform)settings.FindProperty("stationRoot").objectReferenceValue;
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Folder + "StationRoot2.prefab");
        if (prefab == null) throw new InvalidOperationException("Missing StationRoot2 prefab.");
        SetupPrefabs();
        var station = SceneManager.GetActiveScene().GetRootGameObjects().SingleOrDefault(go =>
            PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(go) == Folder + "StationRoot2.prefab");
        if (station == null)
        {
            station = (GameObject)PrefabUtility.InstantiatePrefab(prefab, SceneManager.GetActiveScene());
            Undo.RegisterCreatedObjectUndo(station, "Use panel selection station");
            if (previous != null) station.transform.SetPositionAndRotation(previous.position, previous.rotation);
            station.transform.localScale = Vector3.one;
        }
        Transform reference = station.transform.Find("PlacementReference");
        if (reference == null)
        {
            reference = new GameObject("PlacementReference").transform;
            Undo.RegisterCreatedObjectUndo(reference.gameObject, "Create placement reference");
            Undo.SetTransformParent(reference, station.transform, "Attach placement reference");
            reference.localPosition = Vector3.zero;
            reference.localRotation = Quaternion.identity;
            reference.localScale = Vector3.one;
        }
        Undo.RecordObject(placer, "Assign panel selection station");
        settings.FindProperty("stationRoot").objectReferenceValue = station.transform;
        settings.FindProperty("reference").objectReferenceValue = reference;
        settings.ApplyModifiedProperties();
        PrefabUtility.RecordPrefabInstancePropertyModifications(placer);
        if (previous != null && previous != station.transform) Undo.DestroyObjectImmediate(previous.gameObject);
        StationPlacementSetup.Setup();
        Debug.Log("[PanelSelectionSetup] MRScene now uses StationRoot2. X places the main panel; Accept starts individual chart placement.");
    }

    private static T GetOrAdd<T>(GameObject target) where T : Component =>
        target.TryGetComponent<T>(out var component) ? component : target.AddComponent<T>();

    private static void SetReference(UnityEngine.Object target, string property, UnityEngine.Object value)
    {
        var settings = new SerializedObject(target);
        settings.FindProperty(property).objectReferenceValue = value;
        settings.ApplyModifiedPropertiesWithoutUndo();
    }
}
