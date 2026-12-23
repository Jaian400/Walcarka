using System;
using System.Collections.Generic;
using TMPro;
using UnityEngine;
using XCharts.Runtime;

[DisallowMultipleComponent]
public sealed class PanelPickPanelsController : MonoBehaviour
{
    [Serializable]
    public sealed class ChartChoice
    {
        public string chartId;
        public string displayName;
        public CheckboxMetric checkbox;
        public GameObject chartPrefab;
    }

    [SerializeField] private ChartChoice[] charts = Array.Empty<ChartChoice>();
    [SerializeField] private TMP_Text selectionCounter;
    [SerializeField] private ButtonCustom acceptButton;
    [SerializeField] private GameObject chartFrame;
    [SerializeField] private StationPanelNavigator chartPanelPrefab;
    [SerializeField] private StationPlacer placementController;
    [SerializeField] private StationDataBuffer dataBuffer;
    [SerializeField] private float panelFacingYawOffset = 180f;

    public const int MaximumSelection = 4;
    public int SelectedCount => selectedIds.Count;
    public IReadOnlyList<string> AcceptedChartIds => acceptedIds.AsReadOnly();
    public string Status { get; private set; }

    private readonly HashSet<string> selectedIds = new HashSet<string>(StringComparer.Ordinal);
    private readonly List<string> acceptedIds = new List<string>();
    private readonly Dictionary<string, StationPlacer.PanelTarget> panels =
        new Dictionary<string, StationPlacer.PanelTarget>(StringComparer.Ordinal);
    private bool initialized;
    private bool subscribed;
    private bool ownsPlacement;
    private Color counterDefaultColor;
    private bool hasCounterDefaultColor;

    private void Awake() => Initialize(placementController, dataBuffer);
    private void OnEnable()
    {
        ResolveCounter();
        RefreshSelection();
    }

    private void ResolveCounter()
    {
        if (selectionCounter == null)
        {
            TMP_Text[] labels = GetComponentsInChildren<TMP_Text>(true);
            foreach (TMP_Text label in labels)
            {
                if (label.gameObject.name == "Max" || label.gameObject.name == "Counter")
                {
                    selectionCounter = label;
                    break;
                }
            }
        }

        if (selectionCounter != null && !hasCounterDefaultColor)
        {
            counterDefaultColor = selectionCounter.color;
            hasCounterDefaultColor = true;
        }
    }

    public void Initialize(StationPlacer placer, StationDataBuffer buffer)
    {
        ResolveCounter();
        if (placer != null && placementController != placer)
        {
            Unsubscribe();
            placementController = placer;
        }
        if (buffer != null) dataBuffer = buffer;
        if (placementController == null)
        {
            var candidates = FindObjectsByType<StationPlacer>(FindObjectsSortMode.None);
            if (candidates.Length == 1) placementController = candidates[0];
        }
        if (!initialized)
        {
            if (!ValidateChoices(out string error))
            {
                Status = error;
                Debug.LogError($"[{nameof(PanelPickPanelsController)}] {error}", this);
                return;
            }
            foreach (CheckboxMetric checkbox in GetComponentsInChildren<CheckboxMetric>(true))
                checkbox.SetSelectable(false);
            foreach (ChartChoice choice in charts)
                choice.checkbox.Bind(this, choice.chartId, choice.displayName);
            if (acceptButton != null) acceptButton.onClick.AddListener(AcceptSelection);
            initialized = true;
        }
        if (placementController != null && !subscribed)
        {
            placementController.PanelPlacementFinished += OnPlacementFinished;
            subscribed = true;
        }
        RefreshSelection();
    }

    private bool ValidateChoices(out string error)
    {
        error = null;
        if (charts == null || charts.Length == 0) error = "Configure the available charts.";
        else if (float.IsNaN(panelFacingYawOffset) || float.IsInfinity(panelFacingYawOffset))
            error = "Panel facing offset must be finite.";
        if (error != null) return false;
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var checkboxes = new HashSet<CheckboxMetric>();
        foreach (ChartChoice choice in charts)
        {
            if (choice == null || string.IsNullOrWhiteSpace(choice.chartId) || !ids.Add(choice.chartId) ||
                choice.checkbox == null || !choice.checkbox.transform.IsChildOf(transform) ||
                !checkboxes.Add(choice.checkbox) || choice.chartPrefab == null || choice.chartPrefab.scene.IsValid())
            {
                error = "Each chart needs a unique ID, its own child checkbox and a chart prefab asset.";
                return false;
            }
        }
        return true;
    }

    public bool TrySetSelected(CheckboxMetric checkbox, bool selected)
    {
        if (!initialized || !isActiveAndEnabled || checkbox == null ||
            (placementController != null && placementController.IsPlacementInProgress)) return false;
        ChartChoice choice = Array.Find(charts, item => item.checkbox == checkbox);
        if (choice == null || (selected && !selectedIds.Contains(choice.chartId) && SelectedCount >= MaximumSelection))
            return false;
        if (selected) selectedIds.Add(choice.chartId);
        else selectedIds.Remove(choice.chartId);
        RefreshSelection();
        return true;
    }

    private void RefreshSelection()
    {
        ResolveCounter();
        if (selectionCounter != null)
        {
            selectionCounter.text = $"{SelectedCount}/{MaximumSelection}";
            if (hasCounterDefaultColor)
                selectionCounter.color = SelectedCount >= MaximumSelection ? Color.red : counterDefaultColor;
        }
        if (!initialized) return;
        bool busy = placementController != null && placementController.IsPlacementInProgress;
        foreach (ChartChoice choice in charts)
        {
            bool selected = selectedIds.Contains(choice.chartId);
            choice.checkbox.SetSelected(selected);
            choice.checkbox.SetSelectable(!busy && (selected || SelectedCount < MaximumSelection));
        }
    }

    public void AcceptSelection()
    {
        if (!Application.isPlaying || !initialized || !isActiveAndEnabled || SelectedCount == 0 ||
            placementController == null || !placementController.HasPlaced || placementController.IsPlacementInProgress) return;
        var pending = new List<StationPlacer.PanelTarget>();
        var requested = new List<string>();
        int prepareSpikeId = WalcarkaProfiler.BeginSpikeCapture(
            "PANEL_ACCEPT_PREPARE",
            $"selected={SelectedCount}");
        try
        {
            foreach (ChartChoice choice in charts)
            {
                if (!selectedIds.Contains(choice.chartId)) continue;
                requested.Add(choice.chartId);
                if (!panels.TryGetValue(choice.chartId, out var target) || target.Root == null)
                {
                    target = CreatePanel(choice);
                    panels[choice.chartId] = target;
                }
                pending.Add(target);
            }
        }
        catch (Exception exception)
        {
            Status = "Could not prepare chart panels.";
            Debug.LogException(exception, this);
            return;
        }
        finally
        {
            WalcarkaProfiler.EndSpikeCapture(prepareSpikeId);
        }
        ownsPlacement = pending.Count > 0;
        if (ownsPlacement && !placementController.BeginPanelPlacement(pending))
        {
            ownsPlacement = false;
            Status = placementController.Status;
            return;
        }
        // Accept can be pressed again after a completed placement to restart the
        // selected charts from the first panel, without adding another root screen.
        if (ownsPlacement)
        {
            foreach (StationPlacer.PanelTarget target in pending)
                target.IsPlaced = false;
        }
        acceptedIds.Clear();
        acceptedIds.AddRange(requested);
        foreach (var pair in panels)
            if (pair.Value.Root != null)
                pair.Value.Root.gameObject.SetActive(acceptedIds.Contains(pair.Key) && pair.Value.IsPlaced);
        Status = ownsPlacement ? "Place the selected charts." : "Selection applied.";
        RefreshSelection();
    }

    public void RestartSelectedPlacements() => AcceptSelection();

    private StationPlacer.PanelTarget CreatePanel(ChartChoice choice)
    {
        var staging = new GameObject("ChartPanelStaging");
        staging.SetActive(false);
        var panelRoot = new GameObject($"ChartPanel_{choice.chartId}").transform;
        panelRoot.SetParent(staging.transform, false);
        var reference = new GameObject("PlacementReference").transform;
        reference.SetParent(panelRoot, false);
        Transform chartVisual = null;
        try
        {
            Transform frameVisual = null;
            if (chartFrame != null)
            {
                frameVisual = Instantiate(chartFrame, panelRoot, false).transform;
                frameVisual.name = "Panel0";
            }

            chartVisual = Instantiate(choice.chartPrefab, panelRoot, false).transform;
            chartVisual.name = choice.chartPrefab.name;
            chartVisual.localPosition = Vector3.zero;
            chartVisual.localRotation = Quaternion.identity;
            PositionReferenceAtChartCenter(panelRoot, reference, chartVisual);
            if (frameVisual != null)
            {
                frameVisual.localPosition = chartVisual.localPosition;
                frameVisual.localRotation = chartVisual.localRotation;
            }

            string instanceId = Guid.NewGuid().ToString("N");
            foreach (BaseChart chart in chartVisual.GetComponentsInChildren<BaseChart>(true))
                chart.chartName = $"PlacedChart_{instanceId}";
            if (dataBuffer != null)
                foreach (ChartManagerMR manager in chartVisual.GetComponentsInChildren<ChartManagerMR>(true))
                    manager.BindDataBuffer(dataBuffer);

            panelRoot.SetParent(null, false);
            panelRoot.localScale = Vector3.one;
            panelRoot.gameObject.SetActive(false);
            return new StationPlacer.PanelTarget(choice.chartId, choice.displayName, panelRoot,
                reference, new Vector2(0.8f, 0.8f), panelFacingYawOffset);
        }
        catch
        {
            if (panelRoot != null) Destroy(panelRoot.gameObject);
            throw;
        }
        finally { Destroy(staging); }
    }

    private static void PositionReferenceAtChartCenter(Transform panelRoot, Transform reference, Transform chartVisual)
    {
        Canvas canvas = chartVisual.GetComponentInChildren<Canvas>(true);
        RectTransform rect = canvas != null ? canvas.transform as RectTransform : null;
        if (rect != null)
        {
            var corners = new Vector3[4];
            rect.GetWorldCorners(corners);
            Vector3 center = (corners[0] + corners[1] + corners[2] + corners[3]) * 0.25f;
            reference.localPosition = panelRoot.InverseTransformPoint(center);
            return;
        }

        Renderer[] renderers = chartVisual.GetComponentsInChildren<Renderer>(true);
        if (renderers.Length == 0) return;
        Bounds bounds = renderers[0].bounds;
        for (int i = 1; i < renderers.Length; i++) bounds.Encapsulate(renderers[i].bounds);
        reference.localPosition = panelRoot.InverseTransformPoint(bounds.center);
    }

    private void OnPlacementFinished(bool cancelled)
    {
        if (!ownsPlacement) return;
        ownsPlacement = false;
        Status = cancelled ? "Placement cancelled. Accept to place the remaining charts." : "Charts placed.";
        RefreshSelection();
    }

    private void Unsubscribe()
    {
        if (subscribed && placementController != null)
            placementController.PanelPlacementFinished -= OnPlacementFinished;
        subscribed = false;
    }

    private void OnDestroy()
    {
        if (ownsPlacement && placementController != null) placementController.CancelPlacement();
        Unsubscribe();
        if (acceptButton != null) acceptButton.onClick.RemoveListener(AcceptSelection);
        foreach (var target in panels.Values)
            if (target.Root != null) Destroy(target.Root.gameObject);
    }
}
