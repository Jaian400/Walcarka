using UnityEngine;
using XCharts.Runtime;
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Stopwatch = System.Diagnostics.Stopwatch;

public class ChartManager : MonoBehaviour
{
    public LineChart chart;

    public enum MetricType { Velocity, Current, Torque }
    public MetricType selectedMetric;

    [Header("Profiling Settings")]
    [SerializeField] private bool enableProfiling = true;
    [SerializeField, Min(0.25f)] private float profilingWindowSeconds = 1f;

    private int pointsAddedThisWindow;
    private double chartApiTimeThisWindowMs;
    private double windowElapsedSeconds;
    private long managedHeapAtWindowStart;
    private string logFilePath;
    private readonly List<float> frameTimesThisWindowMs = new List<float>(128);

    private const string ProfilerHeader =
        "Timestamp;Metric;WindowFrames;PointsAdded;ChartApiTime_ms;FrameTimeMean_ms;FrameTimeP50_ms;FrameTimeP95_ms;FrameTimeP99_ms;ChartApiImpact_Percent;WindowFPS;ManagedHeapDelta_KB";

    private void Start()
    {
        if (chart == null)
            chart = GetComponent<LineChart>();

        if (chart == null)
        {
            Debug.LogError("ChartManager: brak komponentu LineChart.");
            enabled = false;
            return;
        }

        if (chart.series != null && chart.series.Count > 0)
        {
            chart.series[0].animation.enable = false;
            chart.series[0].symbol.show = false;
        }
        ConfigureAxes();

        if (!enableProfiling)
            return;

        // Separate schema from the legacy per-sampled-frame CSV.
        logFilePath = Path.Combine(Application.persistentDataPath, "chart_profiler_results_v2.csv");
        if (!File.Exists(logFilePath) || new FileInfo(logFilePath).Length == 0)
        {
            File.WriteAllText(logFilePath, ProfilerHeader + Environment.NewLine, Encoding.UTF8);
        }

        managedHeapAtWindowStart = GC.GetTotalMemory(false);
        Debug.Log($"[PROFILER] Windowed chart profiler: {logFilePath}");
    }

    public void ConfigureAxes()
    {
        if (chart == null)
            return;

        var xAxis = chart.GetChartComponent<XAxis>();
        var yAxis = chart.GetChartComponent<YAxis>();

        if (xAxis != null)
        {
            xAxis.animation.show = false;
            xAxis.type = Axis.AxisType.Time;
            xAxis.axisLabel.show = true;
            xAxis.axisLabel.textStyle.fontSize = 30;
            xAxis.axisName.name = "Czas";
        }

        if (yAxis != null)
        {
            yAxis.animation.show = false;
            yAxis.minMaxType = Axis.AxisMinMaxType.Default;
            yAxis.splitNumber = 5;
            yAxis.axisLabel.show = true;
            yAxis.axisLabel.textStyle.fontSize = 30;
            yAxis.axisName.name = GetAxisName();
        }

        chart.RefreshChart();
    }

    private string GetAxisName()
    {
        switch (selectedMetric)
        {
            case MetricType.Velocity: return "Prêdkoœæ [m/min]";
            case MetricType.Current: return "Pr¹d [A]";
            case MetricType.Torque: return "Moment [kNm]";
            default: return "";
        }
    }

    private void OnEnable()
    {
        ConnectionServiceModern.OnDataReceived += UpdateChart;
    }

    private void OnDisable()
    {
        ConnectionServiceModern.OnDataReceived -= UpdateChart;
    }

    private void UpdateChart(RollerData newData)
    {
        if (chart == null || newData == null)
            return;

        float valueToChart = 0f;
        switch (selectedMetric)
        {
            case MetricType.Velocity: valueToChart = newData.velocity; break;
            case MetricType.Current: valueToChart = newData.current; break;
            case MetricType.Torque: valueToChart = newData.torque; break;
        }

        if (enableProfiling)
        {
            long startTicks = Stopwatch.GetTimestamp();
            chart.AddXAxisData(newData.time);
            chart.AddData(0, valueToChart);
            long elapsedTicks = Stopwatch.GetTimestamp() - startTicks;
            chartApiTimeThisWindowMs += elapsedTicks * 1000.0 / Stopwatch.Frequency;
            pointsAddedThisWindow++;
        }
        else
        {
            chart.AddXAxisData(newData.time);
            chart.AddData(0, valueToChart);
        }
    }

    private void LateUpdate()
    {
        if (!enableProfiling || string.IsNullOrEmpty(logFilePath))
            return;

        // Sample every Unity frame, even when no network point arrived.
        float frameSeconds = Time.unscaledDeltaTime;
        if (frameSeconds <= 0f)
            return;

        frameTimesThisWindowMs.Add(frameSeconds * 1000f);
        windowElapsedSeconds += frameSeconds;

        float windowLength = Mathf.Max(0.25f, profilingWindowSeconds);
        if (windowElapsedSeconds >= windowLength)
            WriteProfilerWindow();
    }

    private void WriteProfilerWindow()
    {
        int frameCount = frameTimesThisWindowMs.Count;
        if (frameCount == 0)
            return;

        float[] sortedFrameTimes = frameTimesThisWindowMs.ToArray();
        Array.Sort(sortedFrameTimes);

        double totalFrameTimeMs = 0.0;
        for (int i = 0; i < frameCount; i++)
            totalFrameTimeMs += sortedFrameTimes[i];

        double meanFrameTimeMs = totalFrameTimeMs / frameCount;
        double fps = totalFrameTimeMs > 0.0 ? frameCount * 1000.0 / totalFrameTimeMs : 0.0;
        double chartImpactPercent = totalFrameTimeMs > 0.0
            ? chartApiTimeThisWindowMs / totalFrameTimeMs * 100.0
            : 0.0;
        long managedHeapDeltaBytes = GC.GetTotalMemory(false) - managedHeapAtWindowStart;

        string line = string.Join(";",
            DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture),
            selectedMetric.ToString(),
            frameCount.ToString(CultureInfo.InvariantCulture),
            pointsAddedThisWindow.ToString(CultureInfo.InvariantCulture),
            chartApiTimeThisWindowMs.ToString("F4", CultureInfo.InvariantCulture),
            meanFrameTimeMs.ToString("F4", CultureInfo.InvariantCulture),
            Percentile(sortedFrameTimes, 0.50).ToString("F4", CultureInfo.InvariantCulture),
            Percentile(sortedFrameTimes, 0.95).ToString("F4", CultureInfo.InvariantCulture),
            Percentile(sortedFrameTimes, 0.99).ToString("F4", CultureInfo.InvariantCulture),
            chartImpactPercent.ToString("F2", CultureInfo.InvariantCulture),
            fps.ToString("F2", CultureInfo.InvariantCulture),
            (managedHeapDeltaBytes / 1024.0).ToString("F2", CultureInfo.InvariantCulture));

        try
        {
            File.AppendAllText(logFilePath, line + Environment.NewLine, Encoding.UTF8);
        }
        catch (Exception exception)
        {
            Debug.LogError($"Chart profiler CSV write failed: {exception.Message}");
        }

        frameTimesThisWindowMs.Clear();
        pointsAddedThisWindow = 0;
        chartApiTimeThisWindowMs = 0.0;
        windowElapsedSeconds = 0.0;
        managedHeapAtWindowStart = GC.GetTotalMemory(false);
    }

    private static double Percentile(float[] sortedValues, double percentile)
    {
        if (sortedValues == null || sortedValues.Length == 0)
            return 0.0;

        int index = (int)Math.Ceiling(percentile * sortedValues.Length) - 1;
        index = Math.Max(0, Math.Min(index, sortedValues.Length - 1));
        return sortedValues[index];
    }
}