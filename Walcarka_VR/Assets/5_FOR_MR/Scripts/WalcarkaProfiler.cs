using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using UnityEngine;
using Stopwatch = System.Diagnostics.Stopwatch;

/// <summary>
/// Non-intrusive MR operation & frame-time profiler aligned with OVR Metrics Tool CSV exports.
/// Buffers CSV writes in memory so flash I/O never perturbs measured spans, flushing on safe idle
/// intervals and on Android pause / quit / destroy.
/// </summary>
[DisallowMultipleComponent]
public sealed class WalcarkaProfiler : MonoBehaviour
{
    private const string VisibleChartsCategory = "VISIBLE_CHARTS";
    private const string VisibleChartsTagPrefix = "ACTIVE_CHARTS";
    private const double PeriodicFlushIntervalSeconds = 5.0;
    private const float SpikePreRollSeconds = 1.0f;
    private const float SpikePostRollSeconds = 1.0f;
    private const float FrameWindowLengthSeconds = 1.0f;

    [Header("Profiler Settings")]
    [SerializeField] private bool forwardMarkersToOvrMetricsTool = false;
    [SerializeField] private bool acquireAndroidLowLatencyWifiLock = false;

    private static WalcarkaProfiler _instance;
    private static volatile bool _isRunning;
    private static volatile bool _shuttingDown;
    private static int _activeChartCount;
    private static volatile bool _stationPlaced;
    private static volatile bool _placingPanels;

    private readonly object gate = new object();
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly ConcurrentQueue<QueuedMarker> pendingOvrMarkers = new ConcurrentQueue<QueuedMarker>();

    private readonly List<string> pendingEventRows = new List<string>(512);
    private readonly List<string> pendingSpikeRows = new List<string>(2048);
    private readonly List<string> pendingWindowRows = new List<string>(256);
    private readonly List<string> pendingChartRows = new List<string>(512);

    private readonly Dictionary<string, string> openStateWindows = new Dictionary<string, string>(StringComparer.Ordinal);
    private readonly Queue<FrameSample> recentFrames = new Queue<FrameSample>(128);
    private readonly List<SpikeCapture> activeSpikeCaptures = new List<SpikeCapture>(8);
    private readonly List<float> windowFrameTimesMs = new List<float>(128);

    private int mainThreadId;
    private int latestFrame;
    private double latestUnityRealtimeMs;
    private int activeTimedSpans;
    private int nextSpikeBatchId;
    private double windowElapsedSeconds;
    private double flushTimerSeconds;
    private int lastLoggedVisibleCharts = -1;
    private bool lastLoggedSteadyActive;

    private string sessionStamp;
    private string eventsOutputPath;
    private string spikeOutputPath;
    private string windowOutputPath;
    private string chartProfilerOutputPath;

#if UNITY_ANDROID && !UNITY_EDITOR
    private AndroidJavaObject wifiLock;
    private AndroidJavaObject multicastLock;
#endif

    private struct QueuedMarker
    {
        public string marker;
        public double queuedAtMs;
    }

    private struct FrameSample
    {
        public double realtimeMs;
        public int frame;
        public float frameTimeMs;
    }

    private struct SpikeRow
    {
        public string phase;
        public double realtimeMs;
        public int frame;
        public float frameTimeMs;
        public string marker;
    }

    private sealed class SpikeCapture
    {
        public int batchId;
        public string eventTag;
        public string context;
        public bool spanOpen;
        public double startRealtimeMs;
        public double postRollEndRealtimeMs;
        public long startTicks;
        public long startHeapBytes;
        public double spanDurationMs;
        public double heapDeltaKb;
        public readonly List<SpikeRow> rows = new List<SpikeRow>(256);
    }

    public static bool IsRunning => _isRunning && !_shuttingDown;
    public static int ActiveChartCount => Math.Max(0, _activeChartCount);
    public static string SessionStamp => _instance != null ? _instance.sessionStamp : string.Empty;
    public string OutputPath => eventsOutputPath;

    public static WalcarkaProfiler Instance
    {
        get
        {
            if (!ReferenceEquals(_instance, null))
                return _instance;

            if (_shuttingDown || !Application.isPlaying)
                return null;

            var existing = FindFirstObjectByType<WalcarkaProfiler>();
            if (existing != null)
            {
                _instance = existing;
            }
            else
            {
                var go = new GameObject(nameof(WalcarkaProfiler));
                _instance = go.AddComponent<WalcarkaProfiler>();
            }
            return _instance;
        }
    }

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    private static void AutoInitializeOnPlay()
    {
        _shuttingDown = false;
        _activeChartCount = 0;
        _stationPlaced = false;
        _placingPanels = false;
        _ = Instance;
    }

    private void Awake()
    {
        if (!ReferenceEquals(_instance, null) && _instance != this)
        {
            Destroy(gameObject);
            return;
        }

        _instance = this;
        _shuttingDown = false;
        mainThreadId = Thread.CurrentThread.ManagedThreadId;
        latestFrame = Time.frameCount;
        latestUnityRealtimeMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        DontDestroyOnLoad(gameObject);

        sessionStamp = DateTime.Now.ToString("yyyyMMdd_HHmmss_fff", CultureInfo.InvariantCulture);
        string dir = Application.persistentDataPath;

        eventsOutputPath = Path.Combine(dir, $"WalcarkaEvents_{sessionStamp}.csv");
        spikeOutputPath = Path.Combine(dir, $"frame_spike_samples_{sessionStamp}.csv");
        windowOutputPath = Path.Combine(dir, $"frame_window_stats_{sessionStamp}.csv");
        chartProfilerOutputPath = Path.Combine(dir, $"chart_profiler_mr_{sessionStamp}.csv");

        WriteHeaderSafe(eventsOutputPath,
            "UtcTimestamp,ElapsedSinceLoggerStartMs,UnityRealtimeSinceStartupMs,Frame,Event");
        WriteHeaderSafe(spikeOutputPath,
            "BatchId;EventTag;Context;Phase;UnityRealtimeMs;BatchElapsedMs;Frame;FrameTime_ms;FrameFPS;SpanDuration_ms;ManagedHeapDelta_KB;Marker");
        WriteHeaderSafe(windowOutputPath,
            "UtcTimestamp;ElapsedMs;StateTag;ActiveCharts;WindowFrames;FrameTimeMean_ms;FrameTimeP50_ms;FrameTimeP95_ms;FrameTimeP99_ms;FrameTimeMax_ms;WindowFPS;ManagedHeap_KB");
        WriteHeaderSafe(chartProfilerOutputPath,
            "UtcTimestamp;ElapsedMs;RecordType;ChartObject;Mode;PrimaryMetric;SeriesCount;PointsProcessed;RebuildOrAppendApi_ms;LateUpdateLayout_ms;WindowFrames;ManagedHeapDelta_KB");

        _isRunning = true;
        AcquireWifiLocksIfConfigured();

        Debug.Log($"[WalcarkaProfiler] Event CSV: {eventsOutputPath}");
        AppendCsvDebugString("LOGGER_START");
        FlushBuffersToDisk(forceIncompleteSpikes: false);
    }

    private void Update()
    {
        double realtimeMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        int frame = Time.frameCount;
        float frameTimeMs = Time.unscaledDeltaTime * 1000f;

        lock (gate)
        {
            latestFrame = frame;
            latestUnityRealtimeMs = realtimeMs;
        }

        if (frameTimeMs > 0f)
        {
            FrameSample sample = new FrameSample
            {
                realtimeMs = realtimeMs,
                frame = frame,
                frameTimeMs = frameTimeMs
            };

            recentFrames.Enqueue(sample);
            double preRollMs = SpikePreRollSeconds * 1000.0;
            while (recentFrames.Count > 0 && realtimeMs - recentFrames.Peek().realtimeMs > preRollMs)
                recentFrames.Dequeue();

            for (int i = activeSpikeCaptures.Count - 1; i >= 0; i--)
            {
                SpikeCapture capture = activeSpikeCaptures[i];
                if (capture.spanOpen)
                {
                    capture.rows.Add(new SpikeRow
                    {
                        phase = "DURING",
                        realtimeMs = realtimeMs,
                        frame = frame,
                        frameTimeMs = frameTimeMs,
                        marker = string.Empty
                    });
                }
                else if (realtimeMs <= capture.postRollEndRealtimeMs)
                {
                    capture.rows.Add(new SpikeRow
                    {
                        phase = "AFTER",
                        realtimeMs = realtimeMs,
                        frame = frame,
                        frameTimeMs = frameTimeMs,
                        marker = string.Empty
                    });
                }
                else
                {
                    SerializeCompletedSpikeCapture(capture);
                    activeSpikeCaptures.RemoveAt(i);
                }
            }
        }

        ForwardPendingMarkersToOvr();
    }

    private void LateUpdate()
    {
        SyncSettledVisibleChartsState();

        float frameSeconds = Time.unscaledDeltaTime;
        if (frameSeconds > 0f)
        {
            windowFrameTimesMs.Add(frameSeconds * 1000f);
            windowElapsedSeconds += frameSeconds;
            flushTimerSeconds += frameSeconds;

            if (windowElapsedSeconds >= FrameWindowLengthSeconds)
                RecordFrameWindowStats();

            if (flushTimerSeconds >= PeriodicFlushIntervalSeconds &&
                activeSpikeCaptures.Count == 0 &&
                Volatile.Read(ref activeTimedSpans) <= 0)
            {
                flushTimerSeconds = 0.0;
                FlushBuffersToDisk(forceIncompleteSpikes: false);
            }
        }
    }

    // -------------------------------------------------------------------------
    // Public Static Instrumentation API (safe on any thread & safe in Edit Mode)
    // -------------------------------------------------------------------------

    public static void LogMarker(string marker)
    {
        if (!_isRunning || _shuttingDown)
            return;
        _instance?.AppendCsvDebugString(marker);
    }

    public static void BeginTimedSpan(string eventName, ref bool spanActive)
    {
        if (spanActive || !_isRunning || _shuttingDown || string.IsNullOrWhiteSpace(eventName))
            return;

        WalcarkaProfiler profiler = _instance;
        if (profiler == null)
            return;

        spanActive = true;
        Interlocked.Increment(ref profiler.activeTimedSpans);
        profiler.AppendCsvDebugString(eventName + "_START");
    }

    public static void EndTimedSpan(string eventName, ref bool spanActive)
    {
        if (!spanActive)
            return;

        spanActive = false;
        WalcarkaProfiler profiler = _instance;
        if (profiler == null || !_isRunning)
            return;

        profiler.AppendCsvDebugString(eventName + "_STOP");
        Interlocked.Decrement(ref profiler.activeTimedSpans);
    }

    public static int BeginSpikeCapture(string eventTag, string context = "")
    {
        if (!_isRunning || _shuttingDown || string.IsNullOrWhiteSpace(eventTag))
            return 0;

        WalcarkaProfiler profiler = _instance;
        if (profiler == null)
            return 0;

        return profiler.BeginSpikeCaptureInternal(eventTag, context ?? string.Empty);
    }

    public static void EndSpikeCapture(int batchId)
    {
        if (batchId <= 0 || !_isRunning)
            return;

        _instance?.EndSpikeCaptureInternal(batchId);
    }

    public static void TransitionStateWindow(string category, string newEventName)
    {
        if (!_isRunning || string.IsNullOrWhiteSpace(category))
            return;

        _instance?.TransitionStateWindowInternal(category, newEventName);
    }

    public static void SetStationPlaced(bool placed)
    {
        _stationPlaced = placed;
    }

    public static void SetPlacingPanels(bool placing)
    {
        _placingPanels = placing;
    }

    public static void RegisterActiveChart()
    {
        Interlocked.Increment(ref _activeChartCount);
    }

    public static void UnregisterActiveChart()
    {
        int updated = Interlocked.Decrement(ref _activeChartCount);
        if (updated < 0)
            Interlocked.Exchange(ref _activeChartCount, 0);
    }

    public static void LogChartProfilerRow(
        string recordType,
        string chartObject,
        string mode,
        string primaryMetric,
        int seriesCount,
        int pointsProcessed,
        double rebuildOrAppendApiMs,
        double lateUpdateLayoutMs,
        int windowFrames,
        double managedHeapDeltaKb)
    {
        if (!_isRunning || _shuttingDown)
            return;

        WalcarkaProfiler profiler = _instance;
        if (profiler == null)
            return;

        string utc = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture);
        string elapsed = profiler.clock.Elapsed.TotalMilliseconds.ToString("F3", CultureInfo.InvariantCulture);
        string row = string.Join(";",
            utc,
            elapsed,
            SanitizeSemicolon(recordType),
            SanitizeSemicolon(chartObject),
            SanitizeSemicolon(mode),
            SanitizeSemicolon(primaryMetric),
            seriesCount.ToString(CultureInfo.InvariantCulture),
            pointsProcessed.ToString(CultureInfo.InvariantCulture),
            rebuildOrAppendApiMs.ToString("F4", CultureInfo.InvariantCulture),
            lateUpdateLayoutMs.ToString("F4", CultureInfo.InvariantCulture),
            windowFrames.ToString(CultureInfo.InvariantCulture),
            managedHeapDeltaKb.ToString("F2", CultureInfo.InvariantCulture));

        lock (profiler.gate)
        {
            profiler.pendingChartRows.Add(row);
        }
    }

    // -------------------------------------------------------------------------
    // Instance Implementation
    // -------------------------------------------------------------------------

    public void AppendCsvDebugString(string marker)
    {
        if (string.IsNullOrWhiteSpace(marker) || !_isRunning)
            return;

        double elapsedNumeric = clock.Elapsed.TotalMilliseconds;
        if (forwardMarkersToOvrMetricsTool)
        {
            pendingOvrMarkers.Enqueue(new QueuedMarker
            {
                marker = marker,
                queuedAtMs = elapsedNumeric
            });
        }

        string utcTimestamp = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture);
        string elapsedMs = elapsedNumeric.ToString("F3", CultureInfo.InvariantCulture);

        int frame;
        double unityRealtimeMs;
        if (Thread.CurrentThread.ManagedThreadId == mainThreadId)
        {
            frame = Time.frameCount;
            unityRealtimeMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        }
        else
        {
            lock (gate)
            {
                frame = latestFrame;
                unityRealtimeMs = latestUnityRealtimeMs;
            }
        }

        string row = string.Join(",",
            EscapeCsv(utcTimestamp),
            elapsedMs,
            unityRealtimeMs.ToString("F3", CultureInfo.InvariantCulture),
            frame.ToString(CultureInfo.InvariantCulture),
            EscapeCsv(marker));

        lock (gate)
        {
            latestFrame = frame;
            latestUnityRealtimeMs = unityRealtimeMs;
            pendingEventRows.Add(row);
        }
    }

    private int BeginSpikeCaptureInternal(string eventTag, string context)
    {
        double nowMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        int frame = Time.frameCount;
        float currentFrameTimeMs = Time.unscaledDeltaTime * 1000f;

        var capture = new SpikeCapture
        {
            batchId = ++nextSpikeBatchId,
            eventTag = eventTag,
            context = SanitizeSemicolon(context),
            spanOpen = true,
            startRealtimeMs = nowMs,
            startTicks = Stopwatch.GetTimestamp(),
            startHeapBytes = GC.GetTotalMemory(false)
        };

        foreach (FrameSample previous in recentFrames)
        {
            capture.rows.Add(new SpikeRow
            {
                phase = "BEFORE",
                realtimeMs = previous.realtimeMs,
                frame = previous.frame,
                frameTimeMs = previous.frameTimeMs,
                marker = string.Empty
            });
        }

        string startMarker = eventTag + "_START";
        capture.rows.Add(new SpikeRow
        {
            phase = "BOUNDARY",
            realtimeMs = nowMs,
            frame = frame,
            frameTimeMs = currentFrameTimeMs,
            marker = startMarker
        });

        activeSpikeCaptures.Add(capture);
        Interlocked.Increment(ref activeTimedSpans);
        AppendCsvDebugString(startMarker);
        return capture.batchId;
    }

    private void EndSpikeCaptureInternal(int batchId)
    {
        SpikeCapture target = null;
        for (int i = activeSpikeCaptures.Count - 1; i >= 0; i--)
        {
            if (activeSpikeCaptures[i].batchId == batchId && activeSpikeCaptures[i].spanOpen)
            {
                target = activeSpikeCaptures[i];
                break;
            }
        }
        if (target == null)
            return;

        long elapsedTicks = Stopwatch.GetTimestamp() - target.startTicks;
        target.spanDurationMs = elapsedTicks * 1000.0 / Stopwatch.Frequency;
        target.heapDeltaKb = (GC.GetTotalMemory(false) - target.startHeapBytes) / 1024.0;

        double nowMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        string stopMarker = target.eventTag + "_STOP";
        AppendCsvDebugString(stopMarker);
        Interlocked.Decrement(ref activeTimedSpans);

        target.rows.Add(new SpikeRow
        {
            phase = "BOUNDARY",
            realtimeMs = nowMs,
            frame = Time.frameCount,
            frameTimeMs = Time.unscaledDeltaTime * 1000f,
            marker = stopMarker
        });
        target.spanOpen = false;
        target.postRollEndRealtimeMs = nowMs + SpikePostRollSeconds * 1000.0;
    }

    private void SerializeCompletedSpikeCapture(SpikeCapture capture)
    {
        if (capture == null || capture.rows.Count == 0)
            return;

        string batchText = capture.batchId.ToString(CultureInfo.InvariantCulture);
        string tagText = SanitizeSemicolon(capture.eventTag);
        string spanText = capture.spanDurationMs.ToString("F4", CultureInfo.InvariantCulture);
        string heapText = capture.heapDeltaKb.ToString("F2", CultureInfo.InvariantCulture);

        lock (gate)
        {
            for (int i = 0; i < capture.rows.Count; i++)
            {
                SpikeRow row = capture.rows[i];
                float fps = row.frameTimeMs > 0f ? 1000f / row.frameTimeMs : 0f;
                pendingSpikeRows.Add(string.Join(";",
                    batchText,
                    tagText,
                    capture.context,
                    row.phase,
                    row.realtimeMs.ToString("F3", CultureInfo.InvariantCulture),
                    (row.realtimeMs - capture.startRealtimeMs).ToString("F3", CultureInfo.InvariantCulture),
                    row.frame.ToString(CultureInfo.InvariantCulture),
                    row.frameTimeMs.ToString("F4", CultureInfo.InvariantCulture),
                    fps.ToString("F2", CultureInfo.InvariantCulture),
                    spanText,
                    heapText,
                    row.marker));
            }
        }
        capture.rows.Clear();
    }

    private void TransitionStateWindowInternal(string category, string newEventName)
    {
        string normalized = string.IsNullOrWhiteSpace(newEventName) ? null : newEventName.Trim();
        string previous;
        lock (gate)
        {
            openStateWindows.TryGetValue(category, out previous);
            if (string.Equals(previous, normalized, StringComparison.Ordinal))
                return;

            if (normalized == null)
                openStateWindows.Remove(category);
            else
                openStateWindows[category] = normalized;
        }

        if (!string.IsNullOrEmpty(previous))
            AppendCsvDebugString(previous + "_STOP");
        if (!string.IsNullOrEmpty(normalized))
            AppendCsvDebugString(normalized + "_START");
    }

    private void CloseAllStateWindows()
    {
        List<string> toClose = null;
        lock (gate)
        {
            if (openStateWindows.Count > 0)
            {
                toClose = new List<string>(openStateWindows.Values);
                openStateWindows.Clear();
            }
        }

        if (toClose == null)
            return;

        for (int i = 0; i < toClose.Count; i++)
        {
            if (!string.IsNullOrEmpty(toClose[i]))
                AppendCsvDebugString(toClose[i] + "_STOP");
        }
    }

    private void SyncSettledVisibleChartsState()
    {
        bool steadyActive = _stationPlaced && !_placingPanels;
        int charts = ActiveChartCount;
        if (steadyActive == lastLoggedSteadyActive && (!steadyActive || charts == lastLoggedVisibleCharts))
            return;

        lastLoggedSteadyActive = steadyActive;
        lastLoggedVisibleCharts = steadyActive ? charts : -1;
        string targetWindow = steadyActive
            ? $"{VisibleChartsTagPrefix}_{charts.ToString(CultureInfo.InvariantCulture)}"
            : null;
        TransitionStateWindowInternal(VisibleChartsCategory, targetWindow);
    }

    private void RecordFrameWindowStats()
    {
        int count = windowFrameTimesMs.Count;
        if (count == 0)
            return;

        float[] sorted = windowFrameTimesMs.ToArray();
        Array.Sort(sorted);

        double totalMs = 0.0;
        for (int i = 0; i < count; i++)
            totalMs += sorted[i];

        double meanMs = totalMs / count;
        double fps = totalMs > 0.0 ? count * 1000.0 / totalMs : 0.0;
        double maxMs = sorted[count - 1];
        double heapKb = GC.GetTotalMemory(false) / 1024.0;

        string stateSummary;
        lock (gate)
        {
            if (openStateWindows.Count == 0)
            {
                stateSummary = "UNMARKED";
            }
            else
            {
                var parts = new List<string>(openStateWindows.Count);
                foreach (var pair in openStateWindows)
                    parts.Add(pair.Value);
                parts.Sort(StringComparer.Ordinal);
                stateSummary = string.Join("|", parts);
            }
        }

        string row = string.Join(";",
            DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture),
            clock.Elapsed.TotalMilliseconds.ToString("F3", CultureInfo.InvariantCulture),
            SanitizeSemicolon(stateSummary),
            ActiveChartCount.ToString(CultureInfo.InvariantCulture),
            count.ToString(CultureInfo.InvariantCulture),
            meanMs.ToString("F4", CultureInfo.InvariantCulture),
            Percentile(sorted, 0.50).ToString("F4", CultureInfo.InvariantCulture),
            Percentile(sorted, 0.95).ToString("F4", CultureInfo.InvariantCulture),
            Percentile(sorted, 0.99).ToString("F4", CultureInfo.InvariantCulture),
            maxMs.ToString("F4", CultureInfo.InvariantCulture),
            fps.ToString("F2", CultureInfo.InvariantCulture),
            heapKb.ToString("F2", CultureInfo.InvariantCulture));

        lock (gate)
        {
            pendingWindowRows.Add(row);
        }

        windowFrameTimesMs.Clear();
        windowElapsedSeconds = 0.0;
    }

    private void FlushBuffersToDisk(bool forceIncompleteSpikes)
    {
        if (forceIncompleteSpikes && activeSpikeCaptures.Count > 0)
        {
            for (int i = 0; i < activeSpikeCaptures.Count; i++)
            {
                SpikeCapture capture = activeSpikeCaptures[i];
                if (capture.spanOpen)
                {
                    long elapsedTicks = Stopwatch.GetTimestamp() - capture.startTicks;
                    capture.spanDurationMs = elapsedTicks * 1000.0 / Stopwatch.Frequency;
                    capture.heapDeltaKb = (GC.GetTotalMemory(false) - capture.startHeapBytes) / 1024.0;
                    AppendCsvDebugString(capture.eventTag + "_STOP");
                    capture.spanOpen = false;
                }
                SerializeCompletedSpikeCapture(capture);
            }
            activeSpikeCaptures.Clear();
        }

        List<string> eventsBatch = null;
        List<string> spikesBatch = null;
        List<string> windowsBatch = null;
        List<string> chartsBatch = null;

        lock (gate)
        {
            if (pendingEventRows.Count > 0)
            {
                eventsBatch = new List<string>(pendingEventRows);
                pendingEventRows.Clear();
            }
            if (pendingSpikeRows.Count > 0)
            {
                spikesBatch = new List<string>(pendingSpikeRows);
                pendingSpikeRows.Clear();
            }
            if (pendingWindowRows.Count > 0)
            {
                windowsBatch = new List<string>(pendingWindowRows);
                pendingWindowRows.Clear();
            }
            if (pendingChartRows.Count > 0)
            {
                chartsBatch = new List<string>(pendingChartRows);
                pendingChartRows.Clear();
            }
        }

        AppendLinesSafe(eventsOutputPath, eventsBatch);
        AppendLinesSafe(spikeOutputPath, spikesBatch);
        AppendLinesSafe(windowOutputPath, windowsBatch);
        AppendLinesSafe(chartProfilerOutputPath, chartsBatch);
    }

    private static void WriteHeaderSafe(string path, string header)
    {
        if (string.IsNullOrEmpty(path))
            return;
        try
        {
            File.WriteAllText(path, header + Environment.NewLine, Encoding.UTF8);
        }
        catch (Exception exception)
        {
            Debug.LogError($"[WalcarkaProfiler] Header write failed ({path}): {exception.Message}");
        }
    }

    private static void AppendLinesSafe(string path, List<string> rows)
    {
        if (string.IsNullOrEmpty(path) || rows == null || rows.Count == 0)
            return;
        try
        {
            using (var writer = new StreamWriter(path, append: true, Encoding.UTF8))
            {
                for (int i = 0; i < rows.Count; i++)
                    writer.WriteLine(rows[i]);
            }
        }
        catch (Exception exception)
        {
            Debug.LogError($"[WalcarkaProfiler] Flush failed ({path}): {exception.Message}");
        }
    }

    private void ForwardPendingMarkersToOvr()
    {
        if (!forwardMarkersToOvrMetricsTool)
            return;

        int pendingAtStart = pendingOvrMarkers.Count;
        for (int i = 0; i < pendingAtStart; i++)
        {
            if (!pendingOvrMarkers.TryDequeue(out QueuedMarker queued))
                break;

            bool appended = false;
            string error = string.Empty;
            try
            {
                appended = OVRMetricsToolSDK.Instance.AppendCsvDebugString(queued.marker);
            }
            catch (Exception exception)
            {
                error = exception.Message;
            }

            if (appended)
                continue;

            if (clock.Elapsed.TotalMilliseconds - queued.queuedAtMs < 5000.0)
            {
                pendingOvrMarkers.Enqueue(queued);
                continue;
            }

            Debug.LogWarning(string.IsNullOrEmpty(error)
                ? $"[WalcarkaProfiler] Marker not accepted by OVR Metrics Tool: {queued.marker}"
                : $"[WalcarkaProfiler] Marker forwarding failed ({queued.marker}): {error}");
        }
    }

    private void AcquireWifiLocksIfConfigured()
    {
#if UNITY_ANDROID && !UNITY_EDITOR
        if (!acquireAndroidLowLatencyWifiLock)
            return;
        try
        {
            using (var unityPlayer = new AndroidJavaClass("com.unity3d.player.UnityPlayer"))
            using (var activity = unityPlayer.GetStatic<AndroidJavaObject>("currentActivity"))
            using (var context = activity.Call<AndroidJavaObject>("getApplicationContext"))
            using (var wifiManager = context.Call<AndroidJavaObject>("getSystemService", "wifi"))
            {
                if (wifiManager != null)
                {
                    // WIFI_MODE_FULL_LOW_LATENCY = 4 (API 29+ / Horizon OS)
                    wifiLock = wifiManager.Call<AndroidJavaObject>("createWifiLock", 4, "WalcarkaLowLatencyLock");
                    wifiLock?.Call("setReferenceCounted", false);
                    wifiLock?.Call("acquire");

                    multicastLock = wifiManager.Call<AndroidJavaObject>("createMulticastLock", "WalcarkaMulticastLock");
                    multicastLock?.Call("setReferenceCounted", false);
                    multicastLock?.Call("acquire");
                    AppendCsvDebugString("WIFI_LOW_LATENCY_LOCK_ACQUIRED");
                }
            }
        }
        catch (Exception exception)
        {
            Debug.LogWarning($"[WalcarkaProfiler] Could not acquire Android WifiLock: {exception.Message}");
        }
#endif
    }

    private void ReleaseWifiLocks()
    {
#if UNITY_ANDROID && !UNITY_EDITOR
        try
        {
            if (wifiLock != null)
            {
                if (wifiLock.Call<bool>("isHeld")) wifiLock.Call("release");
                wifiLock.Dispose();
                wifiLock = null;
            }
            if (multicastLock != null)
            {
                if (multicastLock.Call<bool>("isHeld")) multicastLock.Call("release");
                multicastLock.Dispose();
                multicastLock = null;
            }
        }
        catch (Exception exception)
        {
            Debug.LogWarning($"[WalcarkaProfiler] Error releasing Android WifiLock: {exception.Message}");
        }
#endif
    }

    private static double Percentile(float[] sortedValues, double percentile)
    {
        if (sortedValues == null || sortedValues.Length == 0)
            return 0.0;
        int index = (int)Math.Ceiling(percentile * sortedValues.Length) - 1;
        index = Math.Max(0, Math.Min(index, sortedValues.Length - 1));
        return sortedValues[index];
    }

    private static string EscapeCsv(string value)
    {
        if (string.IsNullOrEmpty(value))
            return string.Empty;
        return "\"" + value.Replace("\"", "\"\"") + "\"";
    }

    private static string SanitizeSemicolon(string value)
    {
        if (string.IsNullOrEmpty(value))
            return string.Empty;
        return value.Replace(';', ',').Replace('\r', ' ').Replace('\n', ' ');
    }

    private void OnApplicationPause(bool paused)
    {
        if (!paused || !_isRunning)
            return;

        if (windowFrameTimesMs.Count > 0)
            RecordFrameWindowStats();
        FlushBuffersToDisk(forceIncompleteSpikes: false);
    }

    private void ShutdownProfiler()
    {
        if (!_isRunning || _shuttingDown)
            return;

        if (windowFrameTimesMs.Count > 0)
            RecordFrameWindowStats();
        CloseAllStateWindows();
        AppendCsvDebugString("LOGGER_STOP");
        ForwardPendingMarkersToOvr();
        FlushBuffersToDisk(forceIncompleteSpikes: true);
        ReleaseWifiLocks();

        _shuttingDown = true;
        _isRunning = false;
    }

    private void OnApplicationQuit()
    {
        ShutdownProfiler();
    }

    private void OnDestroy()
    {
        if (ReferenceEquals(_instance, this))
        {
            ShutdownProfiler();
            _instance = null;
        }
    }
}
