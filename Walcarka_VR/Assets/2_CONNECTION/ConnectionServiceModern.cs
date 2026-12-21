using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using TMPro;

[System.Serializable]
public class RollerData
{
    public string time;
    public float velocity;
    public float current;
    public float torque;
}

public class ConnectionServiceModern : MonoBehaviour
{
    [Header("Network Settings")]
    [Tooltip("Port UDP zdefiniowany w configu serwera")]
    public int udpDiscoveryPort = 9999;
    public int discoveryTimeoutMs = 5000;

    [SerializeField] public TextMeshProUGUI connectionText;
    [SerializeField] public TextMeshProUGUI receviedDataText;

    private TcpClient tcpClient;
    private NetworkStream tcpStream;
    private CancellationTokenSource cancellationTokenSource;
    private readonly object plotDownloadGate = new object();
    private int activePlotDownloads;

    [Header("Image frame capture")]
    [SerializeField] private float imageFrameCaptureBeforeSeconds = 1f;
    [SerializeField] private float imageFrameCaptureAfterSeconds = 1f;

    private readonly Queue<ImageFrameSample> recentImageFrames = new Queue<ImageFrameSample>();
    private readonly List<ImageFrameCapture> pendingImageFrameCaptures = new List<ImageFrameCapture>();
    private ImageFrameCapture activeImageFrameCapture;
    private int nextImageFrameCaptureId;
    private string imageFrameLogPath;

    private struct ImageFrameSample
    {
        public double realtimeMs;
        public int frame;
        public float frameTimeMs;
    }

    private struct ImageFrameLogRow
    {
        public int captureId;
        public string phase;
        public double realtimeMs;
        public int frame;
        public float frameTimeMs;
        public string marker;
    }

    private sealed class ImageFrameCapture
    {
        public int id;
        public bool active;
        public double postCaptureEndRealtimeMs;
        public double startRealtimeMs;
        public readonly List<ImageFrameLogRow> rows = new List<ImageFrameLogRow>(256);
    }

    // ------------------------------------------------------------

    public static event Action<RollerData> OnDataReceived;

    public string ServerIpAddress { get; private set; }


    private void Start()
    {
        string sessionStamp = DateTime.Now.ToString("yyyyMMdd_HHmmss_fff", CultureInfo.InvariantCulture);
        imageFrameLogPath = Path.Combine(Application.persistentDataPath, $"image_transfer_frame_samples_{sessionStamp}.csv");
        if (!File.Exists(imageFrameLogPath) || new FileInfo(imageFrameLogPath).Length == 0)
        {
            File.WriteAllText(
                imageFrameLogPath,
                "BatchId;Phase;UnityRealtimeMs;BatchElapsedMs;Frame;FrameTime_ms;FrameFPS;Marker" + Environment.NewLine,
                Encoding.UTF8);
        }

        // Connect();
    }

    private void Update()
    {
        double realtimeMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        ImageFrameSample sample = new ImageFrameSample
        {
            realtimeMs = realtimeMs,
            frame = Time.frameCount,
            frameTimeMs = Time.unscaledDeltaTime * 1000f
        };

        recentImageFrames.Enqueue(sample);
        float preRollMs = Mathf.Max(0f, imageFrameCaptureBeforeSeconds) * 1000f;
        while (recentImageFrames.Count > 0 && realtimeMs - recentImageFrames.Peek().realtimeMs > preRollMs)
            recentImageFrames.Dequeue();

        for (int i = pendingImageFrameCaptures.Count - 1; i >= 0; i--)
        {
            ImageFrameCapture capture = pendingImageFrameCaptures[i];
            if (capture.active)
                capture.rows.Add(CreateImageFrameLogRow(capture.id, "DURING", sample, ""));
            else if (realtimeMs <= capture.postCaptureEndRealtimeMs)
                capture.rows.Add(CreateImageFrameLogRow(capture.id, "AFTER", sample, ""));
            else
            {
                FlushImageFrameCapture(capture);
                pendingImageFrameCaptures.RemoveAt(i);
            }
        }
    }

    public async void Connect()
    {
        cancellationTokenSource = new CancellationTokenSource();
        connectionText.text = "Szukanie serwera...";

        bool success = await ConnectToBackendAsync(cancellationTokenSource.Token);

        if (success)
        {
            string remoteAddr = tcpClient.Client.RemoteEndPoint.ToString();
            connectionText.text = $"Po³¹czono z: {remoteAddr}";
            connectionText.color = Color.green;
        }
        else
        {
            connectionText.text = "Nie uda³o po³¹czyæ siê z serwerem";
            connectionText.color = Color.red;
        }
    }

    private async Task<bool> ConnectToBackendAsync(CancellationToken token)
    {
        Debug.Log("Rozpoczynam wyszukiwanie serwera (UDP Discovery)...");

        IPEndPoint serverEndpoint = await DiscoverServerAsync(token);

        if (serverEndpoint != null)
        {
            Debug.Log($"Znaleziono serwer! IP: {serverEndpoint.Address}, Port TCP: {serverEndpoint.Port}");
            ServerIpAddress = serverEndpoint.Address.ToString();

            await StartTcpConnectionAsync(serverEndpoint.Address.ToString(), serverEndpoint.Port);
            return tcpClient != null && tcpClient.Connected;
        }
        else
        {
            Debug.LogError("Nie uda³o siê znaleŸæ serwera.");
            return false;
        }
    }

    private async Task<IPEndPoint> DiscoverServerAsync(CancellationToken token)
    {
        using (UdpClient udpClient = new UdpClient())
        {
            udpClient.EnableBroadcast = true;

            byte[] requestData = Encoding.ASCII.GetBytes("DISCOVER_BACKEND_SERVICE");
            IPEndPoint broadcastEndpoint = new IPEndPoint(IPAddress.Broadcast, udpDiscoveryPort);

            try
            {
                WalcarkaProfiler.Instance.AppendCsvDebugString("UDP_DISCOVERY_START");
                await udpClient.SendAsync(requestData, requestData.Length, broadcastEndpoint);

                var receiveTask = udpClient.ReceiveAsync();
                var timeoutTask = Task.Delay(discoveryTimeoutMs, token);

                var completedTask = await Task.WhenAny(receiveTask, timeoutTask);

                if (completedTask == receiveTask)
                {
                    UdpReceiveResult result = receiveTask.Result;
                    string responseMsg = Encoding.ASCII.GetString(result.Buffer).Trim();

                    Debug.Log($"Odebrano odpowiedŸ UDP: {responseMsg}");

                    if (responseMsg.StartsWith("VR_SERVER_ACK"))
                    {
                        string[] parts = responseMsg.Split(':');
                        if (parts.Length >= 3)
                        {
                            string serverName = parts[1];
                            if (int.TryParse(parts[2], out int tcpPort))
                            {
                                return new IPEndPoint(result.RemoteEndPoint.Address, tcpPort);
                            }
                        }

                    }
                }
                else
                {
                    Debug.LogWarning("Timeout wyszukiwania serwera (UDP).");
                }
            }
            catch (Exception ex)
            {
                Debug.LogError($"B³¹d podczas UDP Discovery: {ex.Message}");
            }
            finally
            {
                WalcarkaProfiler.Instance.AppendCsvDebugString("UDP_DISCOVERY_STOP");
            }
        }
        return null;
    }

    private async Task StartTcpConnectionAsync(string ip, int port)
    {
        try
        {
            WalcarkaProfiler.Instance.AppendCsvDebugString("TCP_CONNECT_START");
            tcpClient = new TcpClient();
            Debug.Log($"Próba po³¹czenia TCP z {ip}:{port}...");

            await tcpClient.ConnectAsync(ip, port);
            tcpStream = tcpClient.GetStream();

            Debug.Log("<color=green>Po³¹czono z serwerem TCP!</color>");

        }
        catch (Exception ex)
        {
            Debug.LogError($"B³¹d po³¹czenia TCP: {ex.Message}");
        }
        finally
        {
            WalcarkaProfiler.Instance.AppendCsvDebugString("TCP_CONNECT_STOP");
        }

        if (tcpClient != null && tcpClient.Connected)
            _ = ReceiveTcpDataAsync(cancellationTokenSource.Token);
    }

    private async Task ReceiveTcpDataAsync(CancellationToken token)
    {
        byte[] sizeBuffer = new byte[4];

        WalcarkaProfiler.Instance.AppendCsvDebugString("TCP_DATA_STREAM_START");
        try
        {
            while (!token.IsCancellationRequested && tcpStream != null)
            {
                int bytesRead = await ReadExactlyAsync(tcpStream, sizeBuffer, 4, token);
                if (bytesRead == 0)
                {
                    if (!token.IsCancellationRequested)
                    {
                        Debug.Log("TCP stream closed by server.");
                    }
                    break;
                }
                if (bytesRead != 4)
                {
                    if (!token.IsCancellationRequested)
                        Debug.LogError($"Incomplete TCP size header: {bytesRead}/4 bytes.");
                    break;
                }

                if (BitConverter.IsLittleEndian) Array.Reverse(sizeBuffer);
                uint dataSize = BitConverter.ToUInt32(sizeBuffer, 0);
                if (dataSize == 0 || dataSize > 64 * 1024 * 1024)
                {
                    Debug.LogError($"Invalid TCP payload size: {dataSize} bytes.");
                    break;
                }

                byte[] dataBuffer = new byte[dataSize];
                int payloadBytesRead = await ReadExactlyAsync(tcpStream, dataBuffer, (int)dataSize, token);
                if (payloadBytesRead != (int)dataSize)
                {
                    if (!token.IsCancellationRequested)
                        Debug.LogError($"Incomplete TCP payload: {payloadBytesRead}/{dataSize} bytes.");
                    break;
                }

                string jsonString = System.Text.Encoding.UTF8.GetString(dataBuffer);
                //receviedDataText.text += jsonString;
                RollerData incomingData;
                try
                {
                    incomingData = JsonUtility.FromJson<RollerData>(jsonString);
                }
                catch (Exception ex)
                {
                    Debug.LogError($"Invalid RollerData JSON: {ex.Message}");
                    continue;
                }

                if (incomingData == null)
                {
                    Debug.LogError("Invalid RollerData JSON: deserialized value is null.");
                    continue;
                }

                MainThreadDispatcher.RunOnMainThread(() =>
                {
                    OnDataReceived?.Invoke(incomingData);
                });
            }
        }
        catch (Exception ex)
        {
            Debug.LogError($"B³¹d odczytu: {ex.Message}");
        }
        finally
        {
            WalcarkaProfiler.Instance.AppendCsvDebugString("TCP_DATA_STREAM_STOP");
        }
    }

    private async Task<int> ReadExactlyAsync(NetworkStream stream, byte[] buffer, int count, CancellationToken token)
    {
        int totalRead = 0;
        while (totalRead < count)
        {
            int read = await stream.ReadAsync(buffer, totalRead, count - totalRead, token);
            if (read == 0) return totalRead;
            totalRead += read;
        }
        return totalRead;
    }

    public async Task<Texture2D> DownloadPlotImageAsync(string filename)
    {
        string url = $"http://{ServerIpAddress}:5000/api/plots?filename={filename}";
        BeginPlotDownload();

        try
        {
            using (UnityEngine.Networking.UnityWebRequest uwr = UnityEngine.Networking.UnityWebRequest.Get(url))
            {
                var operation = uwr.SendWebRequest();
                while (!operation.isDone) await Task.Yield();

                if (uwr.result == UnityEngine.Networking.UnityWebRequest.Result.Success)
                {
                    Texture2D tex = new Texture2D(2, 2);
                    if (tex.LoadImage(uwr.downloadHandler.data))
                    {
                        return tex;
                    }
                    Debug.LogError("Plot image response could not be decoded as a texture.");
                    Destroy(tex);
                }
                else
                    Debug.LogError($"Plot image download failed: {uwr.error}");
            }
            return null;
        }
        catch (Exception ex)
        {
            Debug.LogError($"Plot image download: {ex.Message}");
            throw;
        }
        finally
        {
            EndPlotDownload();
        }
    }

    private void BeginImageFrameCapture()
    {
        double nowMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        ImageFrameCapture capture = new ImageFrameCapture
        {
            id = ++nextImageFrameCaptureId,
            active = true,
            startRealtimeMs = nowMs
        };

        foreach (ImageFrameSample previousFrame in recentImageFrames)
            capture.rows.Add(CreateImageFrameLogRow(capture.id, "BEFORE", previousFrame, ""));

        ImageFrameSample boundary = new ImageFrameSample
        {
            realtimeMs = nowMs,
            frame = Time.frameCount,
            frameTimeMs = Time.unscaledDeltaTime * 1000f
        };
        capture.rows.Add(CreateImageFrameLogRow(capture.id, "BOUNDARY", boundary, "PLOT_TEXTURE_DOWNLOAD_START"));
        pendingImageFrameCaptures.Add(capture);
        activeImageFrameCapture = capture;
    }

    private void EndImageFrameCapture()
    {
        if (activeImageFrameCapture == null)
            return;

        double nowMs = Time.realtimeSinceStartupAsDouble * 1000.0;
        ImageFrameCapture capture = activeImageFrameCapture;
        ImageFrameSample boundary = new ImageFrameSample
        {
            realtimeMs = nowMs,
            frame = Time.frameCount,
            frameTimeMs = Time.unscaledDeltaTime * 1000f
        };
        capture.rows.Add(CreateImageFrameLogRow(capture.id, "BOUNDARY", boundary, "PLOT_TEXTURE_DOWNLOAD_STOP"));
        capture.active = false;
        capture.postCaptureEndRealtimeMs = nowMs + Mathf.Max(0f, imageFrameCaptureAfterSeconds) * 1000f;
        activeImageFrameCapture = null;
    }

    private static ImageFrameLogRow CreateImageFrameLogRow(
        int captureId, string phase, ImageFrameSample sample, string marker)
    {
        return new ImageFrameLogRow
        {
            captureId = captureId,
            phase = phase,
            realtimeMs = sample.realtimeMs,
            frame = sample.frame,
            frameTimeMs = sample.frameTimeMs,
            marker = marker
        };
    }

    private void FlushImageFrameCapture(ImageFrameCapture capture)
    {
        if (string.IsNullOrEmpty(imageFrameLogPath) || capture.rows.Count == 0)
            return;

        try
        {
            using (StreamWriter writer = new StreamWriter(imageFrameLogPath, true, Encoding.UTF8))
            {
                foreach (ImageFrameLogRow row in capture.rows)
                {
                    float frameFps = row.frameTimeMs > 0f ? 1000f / row.frameTimeMs : 0f;
                    writer.WriteLine(string.Join(";",
                        row.captureId.ToString(CultureInfo.InvariantCulture),
                        row.phase,
                        row.realtimeMs.ToString("F3", CultureInfo.InvariantCulture),
                        (row.realtimeMs - capture.startRealtimeMs).ToString("F3", CultureInfo.InvariantCulture),
                        row.frame.ToString(CultureInfo.InvariantCulture),
                        row.frameTimeMs.ToString("F4", CultureInfo.InvariantCulture),
                        frameFps.ToString("F2", CultureInfo.InvariantCulture),
                        row.marker));
                }
            }
            capture.rows.Clear();
        }
        catch (Exception exception)
        {
            Debug.LogError($"Image frame CSV write failed: {exception.Message}");
        }
    }

    private void BeginPlotDownload()
    {
        bool isFirstActiveDownload;
        lock (plotDownloadGate)
        {
            isFirstActiveDownload = activePlotDownloads == 0;
            activePlotDownloads++;
        }

        if (isFirstActiveDownload)
        {
            WalcarkaProfiler.Instance.AppendCsvDebugString("PLOT_TEXTURE_DOWNLOAD_START");
            BeginImageFrameCapture();
        }
    }

    private void EndPlotDownload()
    {
        bool isLastActiveDownload;
        lock (plotDownloadGate)
        {
            if (activePlotDownloads <= 0)
            {
                Debug.LogWarning("PLOT_TEXTURE_DOWNLOAD finished with no active request.");
                return;
            }

            activePlotDownloads--;
            isLastActiveDownload = activePlotDownloads == 0;
        }

        if (isLastActiveDownload)
        {
            WalcarkaProfiler.Instance.AppendCsvDebugString("PLOT_TEXTURE_DOWNLOAD_STOP");
            EndImageFrameCapture();
        }
    }

    private void OnDestroy()
    {
        foreach (ImageFrameCapture capture in pendingImageFrameCaptures)
            FlushImageFrameCapture(capture);
        pendingImageFrameCaptures.Clear();
        activeImageFrameCapture = null;

        if (cancellationTokenSource != null)
        {
            cancellationTokenSource.Cancel();
            cancellationTokenSource.Dispose();
        }

        if (tcpStream != null) tcpStream.Close();
        if (tcpClient != null) tcpClient.Close();

        Debug.Log("Po³¹czenie zamkniête poprawnie.");
    }
}
