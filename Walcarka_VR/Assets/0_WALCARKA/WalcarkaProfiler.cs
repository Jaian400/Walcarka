using System;
using System.Collections.Concurrent;
using Stopwatch = System.Diagnostics.Stopwatch;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;

public sealed class WalcarkaProfiler : MonoBehaviour
{
    private bool forwardMarkersToOvrMetricsTool = false;

    public static WalcarkaProfiler Instance
    {
        get
        {
            if (!ReferenceEquals(_instance, null))
                return _instance;

            var existing = FindObjectOfType<WalcarkaProfiler>();
            if (existing != null)
                _instance = existing;
            else
            {
                var go = new GameObject(nameof(WalcarkaProfiler));
                _instance = go.AddComponent<WalcarkaProfiler>();
            }
            return _instance;
        }
    }

    private static WalcarkaProfiler _instance;
    private readonly object gate = new object();
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly ConcurrentQueue<QueuedMarker> pendingOvrMarkers = new ConcurrentQueue<QueuedMarker>();
    private string outputPath;
    private int latestFrame;
    private double latestUnityRealtimeMs;

    private struct QueuedMarker
    {
        public string marker;
        public double queuedAtMs;
    }

    public string OutputPath => outputPath;

    private void Awake()
    {
        if (!ReferenceEquals(_instance, null) && _instance != this)
        {
            Destroy(gameObject);
            return;
        }

        _instance = this;
        DontDestroyOnLoad(gameObject);

        outputPath = Path.Combine(
            Application.persistentDataPath,
            $"WalcarkaEvents_{DateTime.Now:yyyyMMdd_HHmmss_fff}.csv");
        File.WriteAllText(
            outputPath,
            "UtcTimestamp,ElapsedSinceLoggerStartMs,UnityRealtimeSinceStartupMs,Frame,Event" + Environment.NewLine,
            Encoding.UTF8);

        Debug.Log($"Walcarka event CSV: {outputPath}");
        AppendCsvDebugString("LOGGER_START");
    }

    private void Update()
    {
        lock (gate)
        {
            latestFrame = Time.frameCount;
            latestUnityRealtimeMs = Time.realtimeSinceStartup * 1000.0;
        }

        ForwardPendingMarkersToOvr();
    }

    public void AppendCsvDebugString(string marker)
    {
        if (string.IsNullOrWhiteSpace(marker))
            return;

        if (forwardMarkersToOvrMetricsTool)
        {
            pendingOvrMarkers.Enqueue(new QueuedMarker
            {
                marker = marker,
                queuedAtMs = clock.Elapsed.TotalMilliseconds
            });
        }

        try
        {
            string utcTimestamp = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture);
            string elapsedMs = clock.Elapsed.TotalMilliseconds.ToString("F3", CultureInfo.InvariantCulture);

            lock (gate)
            {
                string row = string.Join(",",
                    EscapeCsv(utcTimestamp),
                    elapsedMs,
                    latestUnityRealtimeMs.ToString("F3", CultureInfo.InvariantCulture),
                    latestFrame.ToString(CultureInfo.InvariantCulture),
                    EscapeCsv(marker));
                File.AppendAllText(outputPath, row + Environment.NewLine, Encoding.UTF8);
            }
        }
        catch (Exception exception)
        {
            Debug.LogError($"Walcarka event CSV write failed: {exception.Message}");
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
            string error = "";
            try
            {
                appended = OVRMetricsToolSDK.Instance.AppendCsvDebugString(queued.marker);
            }
            catch (Exception exception)
            {
                error = exception.Message;
            }

            if (appended)
            {
                Debug.Log($"Walcarka OVR marker appended: {queued.marker}");
                continue;
            }

            if (clock.Elapsed.TotalMilliseconds - queued.queuedAtMs < 5000.0)
            {
                pendingOvrMarkers.Enqueue(queued);
                continue;
            }

            Debug.LogWarning(string.IsNullOrEmpty(error)
                ? $"Walcarka event marker was not accepted by OVR Metrics Tool: {queued.marker}"
                : $"Walcarka event marker forwarding failed for {queued.marker}: {error}");
        }
    }

    private static string EscapeCsv(string value)
    {
        if (string.IsNullOrEmpty(value))
            return "";
        return "\"" + value.Replace("\"", "\"\"") + "\"";
    }

    private void OnDestroy()
    {
        if (ReferenceEquals(_instance, this))
            _instance = null;
    }

    private void OnApplicationQuit()
    {
        AppendCsvDebugString("LOGGER_STOP");
        ForwardPendingMarkersToOvr();
    }
}
