using TMPro;
using UnityEngine;

[DisallowMultipleComponent]
public sealed class CheckboxMetric : MonoBehaviour
{
    [SerializeField] private Renderer boxRenderer;
    [SerializeField] private Material uncheckedMaterial;
    [SerializeField] private Material checkedMaterial;
    [SerializeField, Min(0)] private int materialSlot;
    [SerializeField] private TMP_Text title;

    public string ChartId { get; private set; }
    public bool IsSelected { get; private set; }
    public bool IsSelectable { get; private set; } = true;

    private PanelPickPanelsController owner;

    private void Awake() => RefreshVisual();

    public void Toggle()
    {
        if (!isActiveAndEnabled || !IsSelectable) return;
        if (owner != null) owner.TrySetSelected(this, !IsSelected);
        else SetSelected(!IsSelected);
    }

    internal void Bind(PanelPickPanelsController controller, string chartId, string displayName)
    {
        owner = controller;
        ChartId = chartId;
        if (title != null && !string.IsNullOrWhiteSpace(displayName)) title.text = displayName;
        RefreshVisual();
    }

    internal void SetSelected(bool selected)
    {
        IsSelected = selected;
        RefreshVisual();
    }

    internal void SetSelectable(bool selectable) => IsSelectable = selectable;

    private void RefreshVisual()
    {
        if (boxRenderer == null) return;
        Material[] materials = boxRenderer.sharedMaterials;
        if (materialSlot < 0 || materialSlot >= materials.Length) return;
        if (uncheckedMaterial == null) uncheckedMaterial = materials[materialSlot];
        Material selected = IsSelected ? checkedMaterial : uncheckedMaterial;
        if (selected == null || materials[materialSlot] == selected) return;
        materials[materialSlot] = selected;
        boxRenderer.sharedMaterials = materials;
    }
}
