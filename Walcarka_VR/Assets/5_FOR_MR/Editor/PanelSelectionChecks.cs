using System;
using System.Reflection;
using TMPro;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

public static class PanelSelectionChecks
{
    private const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    private static int checks;

    [MenuItem("Tools/Walcarka/Validate panel selection")]
    public static void Run()
    {
        checks = 0;
        var previous = SceneManager.GetActiveScene();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
        try
        {
            var placer = new GameObject("TestPanelPlacer").AddComponent<StationQrPlacer>();
            CheckSelection(placer);
            CheckPlacement(placer);
            CheckAuthoredPreview();
        }
        finally
        {
            EditorSceneManager.CloseScene(scene, true);
            SceneManager.SetActiveScene(previous);
        }
        Debug.Log($"[PanelSelectionChecks] PASS: {checks} assertions. Controller interaction and live chart rendering still require Play Mode/headset checks.");
    }

    private static void CheckAuthoredPreview()
    {
        Transform station = new GameObject("TestSinglePanelStation").transform;
        var panel = new GameObject("MainPanel").AddComponent<StationPanelNavigator>();
        panel.transform.SetParent(station, false);
        Transform content = new GameObject("Content").transform;
        content.SetParent(panel.transform, false);
        content.localPosition = new Vector3(0f, 0.367f, 0f);
        Set(panel, "contentRoot", content);
        Transform reference = new GameObject("PlacementReference").transform;
        reference.SetParent(station, false);
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(
            "Assets/5_FOR_MR/Prefabs/Placement/StationPlacementPreviewOne.prefab");
        Require(prefab != null, "Authored single-panel preview exists");
        var preview = (GameObject)PrefabUtility.InstantiatePrefab(prefab, station.gameObject.scene);
        Require(preview.transform.Find("CenterMarker") == null, "Authored preview needs no centre marker");
        StationPlacementChecks.ValidatePreview(preview.transform, station, reference);
        preview.transform.GetChild(0).localPosition += Vector3.right;
        bool rejected = false;
        try { StationPlacementChecks.ValidatePreview(preview.transform, station, reference); }
        catch (InvalidOperationException) { rejected = true; }
        Require(rejected, "Validator rejects a preview offset from its panel");
    }

    private static void CheckSelection(StationQrPlacer placer)
    {
        var root = new GameObject("TestPicker");
        var picker = root.AddComponent<PanelPickPanelsController>();
        var label = new GameObject("Counter", typeof(RectTransform)).AddComponent<TextMeshProUGUI>();
        label.transform.SetParent(root.transform, false);
        var off = new Material(Shader.Find("Hidden/InternalErrorShader"));
        var on = new Material(off);
        try
        {
            var entries = new PanelPickPanelsController.ChartChoice[5];
            for (int i = 0; i < entries.Length; i++)
            {
                var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
                box.transform.SetParent(root.transform, false);
                var checkbox = box.AddComponent<CheckboxMetric>();
                var renderer = box.GetComponent<Renderer>();
                renderer.sharedMaterial = off;
                Set(checkbox, "boxRenderer", renderer);
                Set(checkbox, "uncheckedMaterial", off);
                Set(checkbox, "checkedMaterial", on);
                entries[i] = new PanelPickPanelsController.ChartChoice
                {
                    chartId = "chart" + i, displayName = "Chart " + i, checkbox = checkbox,
                    chartPrefab = AssetDatabase.LoadAssetAtPath<GameObject>("Assets/5_FOR_MR/Prefabs/Charts/PanelVelocity.prefab")
                };
            }
            Set(picker, "charts", entries);
            Set(picker, "selectionCounter", label);
            Set(picker, "chartPanelPrefab", AssetDatabase.LoadAssetAtPath<GameObject>(
                "Assets/5_FOR_MR/Prefabs/StationChartPanel.prefab").GetComponent<StationPanelNavigator>());
            picker.Initialize(placer, null);
            Require(label.text == "0/4", "Counter starts empty");
            for (int i = 0; i < 4; i++) entries[i].checkbox.Toggle();
            Require(picker.SelectedCount == 4 && label.text == "4/4", "Four choices update the counter");
            Require(!entries[4].checkbox.IsSelectable && entries[0].checkbox.IsSelectable, "Limit blocks only unchecked choices");
            entries[4].checkbox.Toggle();
            Require(!entries[4].checkbox.IsSelected && !picker.TrySetSelected(entries[4].checkbox, true), "Fifth choice is rejected");
            Require(entries[4].checkbox.GetComponent<Renderer>().sharedMaterial == off, "Rejected choice keeps unchecked material");
            Require(entries[0].checkbox.GetComponent<Renderer>().sharedMaterial == on, "Accepted choice uses checked material");
            entries[0].checkbox.Toggle();
            entries[4].checkbox.Toggle();
            Require(!entries[0].checkbox.IsSelected && entries[4].checkbox.IsSelected && picker.SelectedCount == 4,
                "Deselecting frees a place immediately");
            Require(picker.AcceptedChartIds.Count == 0, "Checkbox clicks do not commit a selection");
            root.SetActive(false);
            root.SetActive(true);
            Require(picker.SelectedCount == 4 && entries[4].checkbox.IsSelected, "Page switching preserves draft selection");
            var foreign = new GameObject("ForeignCheckbox").AddComponent<CheckboxMetric>();
            Require(!picker.TrySetSelected(foreign, true), "Foreign checkboxes cannot change selection");
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(root);
            UnityEngine.Object.DestroyImmediate(off);
            UnityEngine.Object.DestroyImmediate(on);
        }
    }

    private static void CheckPlacement(StationQrPlacer placer)
    {
        Transform station = new GameObject("TestMainPanel").transform;
        Transform reference = new GameObject("Reference").transform;
        reference.SetParent(station, false);
        Transform controller = new GameObject("TestLeftController").transform;
        controller.position = new Vector3(0.4f, 1.2f, 0f);
        Transform head = new GameObject("TestHead").transform;
        head.position = new Vector3(0f, 1.7f, -1f);
        Transform preview = new GameObject("TestStationPreview").transform;
        preview.gameObject.SetActive(false);
        Set(placer, "stationRoot", station);
        Set(placer, "reference", reference);
        Set(placer, "controllerOrigin", controller);
        Set(placer, "head", head);
        Set(placer, "placementPreview", preview);
        var mainPose = new Pose(new Vector3(2f, 1f, 3f), Quaternion.Euler(0f, 40f, 0f));
        Call(placer, "CompletePlacement", mainPose, "Test main placed");
        var first = Target("first");
        var second = Target("second");
        var third = Target("third");
        int finishes = 0;
        bool cancelled = false;
        placer.PanelPlacementFinished += value => { finishes++; cancelled = value; };
        Require((bool)Call(placer, "BeginPanelPlacementCore", (object)new[] { first, second }), "Queue starts after main placement");
        Require(station.gameObject.activeSelf && placer.HasPlaced && !first.Root.gameObject.activeSelf, "Main panel stays visible while previewing charts");
        Input(placer, true, true);
        Require(placer.State == StationQrPlacer.PlacementState.Placing, "Accept or opening trigger cannot confirm");
        Input(placer);
        Input(placer, true, true);
        Input(placer, tracked: false);
        Require(!first.IsPlaced && placer.State == StationQrPlacer.PlacementState.Placing, "Tracking loss invalidates a locked chart");
        Input(placer, true, true);
        Require(!first.IsPlaced && placer.State == StationQrPlacer.PlacementState.Placing, "Recovery still requires trigger release");
        Input(placer);
        Input(placer, true, true);
        Input(placer);
        Require(first.IsPlaced && !second.IsPlaced && first.Root.gameObject.activeSelf && placer.IsPlacingPanels,
            "First confirmation starts the second preview");
        Pose firstPose = first.ConfirmedPose;
        Input(placer, true, true);
        Require(placer.State == StationQrPlacer.PlacementState.Placing, "Next chart requires its own trigger arming");
        controller.position += Vector3.right;
        Input(placer);
        Input(placer, true, true);
        Input(placer);
        Require(second.IsPlaced && !placer.IsPlacingPanels && placer.HasPlaced && finishes == 1 && !cancelled,
            "Last chart completes the queue once");
        Require((station.position - mainPose.position).sqrMagnitude < 0.000001f &&
                Quaternion.Angle(station.rotation, mainPose.rotation) < 0.001f, "Chart placement preserves the main pose");
        Require((first.Root.position - firstPose.position).sqrMagnitude < 0.000001f &&
                (second.Root.position - first.Root.position).sqrMagnitude > 0.5f, "Charts retain independent poses");
        Require((bool)Call(placer, "BeginPanelPlacementCore", (object)new[] { first, third }), "A placed chart can be repositioned");
        Call(placer, "ProcessPlacementShortcuts", true, false);
        Require(placer.IsPlacingPanels && !first.Root.gameObject.activeSelf && station.gameObject.activeSelf,
            "X restarts the active chart without moving the main panel");
        placer.CancelPlacement();
        Require(!placer.IsPlacingPanels && finishes == 2 && cancelled && !third.Root.gameObject.activeSelf,
            "Cancel ends the queue and hides unplaced charts");
        Require(first.Root.gameObject.activeSelf && second.Root.gameObject.activeSelf &&
                (first.Root.position - firstPose.position).sqrMagnitude < 0.000001f, "Cancel restores the chart's confirmed pose");
        Require((bool)Call(placer, "BeginPanelPlacementCore", (object)new[] { third }), "Remaining chart can be resumed");
        placer.enabled = false;
        Require(!placer.IsPlacingPanels && !third.Root.gameObject.activeSelf && station.gameObject.activeSelf && finishes == 3,
            "Disabling placement cancels pending charts and preserves the main panel");
    }

    private static StationQrPlacer.PanelTarget Target(string id)
    {
        Transform root = new GameObject(id).transform;
        Transform reference = new GameObject("Content").transform;
        reference.SetParent(root, false);
        reference.localPosition = new Vector3(0.1f, 0.2f, 0f);
        root.gameObject.SetActive(false);
        return new StationQrPlacer.PanelTarget(id, id, root, reference, new Vector2(0.8f, 0.8f), 180f);
    }

    private static void Input(StationQrPlacer placer, bool held = false, bool down = false, bool tracked = true) =>
        Call(placer, "ProcessManualInput", tracked, held, down, false, Vector2.zero, 0.016f);

    private static object Call(object target, string name, params object[] args) =>
        target.GetType().GetMethod(name, Private).Invoke(target, args);

    private static void Set(object target, string name, object value) =>
        target.GetType().GetField(name, Private).SetValue(target, value);

    private static void Require(bool condition, string message)
    {
        checks++;
        if (!condition) throw new InvalidOperationException("[PanelSelectionChecks] FAIL: " + message);
    }
}
