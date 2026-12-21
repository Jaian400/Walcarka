# Walcarka Project Context

This file is the authoritative, AI-readable map of the **Walcarka** repository. Read it at the start of every session before inspecting code or making changes, and update it whenever a structural decision changes.

---

## 1. Project Overview

**Walcarka** is an engineering thesis project exploring Virtual Reality (VR) and Mixed Reality (MR) visualization of industrial rolling mill drive signals and process measurements on standalone **Meta Quest 2** and **Meta Quest 3 / 3S** headsets (also testable via Quest Link in the Unity Editor).

| Item | Value |
|---|---|
| Repository root | `Walcarka/` |
| Unity project | `Walcarka/Walcarka_VR/` |
| Unity version | **6000.3.2f1** |
| Target hardware | Meta Quest 3 / 3S (primary MR target), Meta Quest 2 (VR / manual MR fallback) |
| Active MR scene (main/MR branch) | `Walcarka_VR/Assets/Scenes/MRScene.unity` |
| Active VR prototype scene (`old-vr` branch) | `Walcarka_VR/Assets/Scenes/Walcarka.unity` |
| Custom MR scripts & prefabs | `Walcarka_VR/Assets/5_FOR_MR/` |
| Custom VR prototype scripts | `Walcarka_VR/Assets/0_WALCARKA/`, `1_BLACHA/`, `2_CONNECTION/`, `3_ForUI/` |
| Go backend | `Walcarka/BackendService/` |
| Python plot server & OVR metrics analysis | `Walcarka/BackendPython/` |

---

## 2. Project Evolution & Branch Architecture

The repository evolved through four distinct architectural stages (some older stages live on dedicated branches such as `old-vr`, while the full MR application lives on the main MR branch):

1. **Stage 1 — VR Prototype (`old-vr` / `Walcarka.unity`)**:
   - Full virtual environment featuring a 3D rolling mill model (`0_WALCARKA`), an interactive metal workpiece/billet (`1_BLACHA`), live **XCharts** line charts (`3_ForUI`), and an experimental HTTP PNG plot viewer (`PlotImageViewer`).
   - Backend evolved from simple HTTP polling (`/machine-state` returning `omega` and `gap` to `ConnectionService.cs`) to **UDP Broadcast Discovery** + raw **TCP framed JSON streaming** (`RollerData`: 4 fields) consumed by `ConnectionServiceModern.cs`.
2. **Stage 2 — Full TCP Protocol & Buffered Telemetry**:
   - `BackendService` expanded with explicit message envelopes (`protocol.go`), multi-dataset management (`handler/datasets.go`, `GET /datasets`), and the full 11-field `RollerData` schema.
   - Unity client upgraded to `ConnectionServiceMR` + `StationDataBuffer` (2,000-sample ring buffer with atomic dataset swapping).
3. **Stage 3 — Mixed Reality Static Base (v0.8.2 / `MRScene.unity`)**:
   - Transitioned from VR to MR using **Meta XR SDK Passthrough** and **MRUK** (*Mixed Reality Utility Kit*).
   - Introduced `StationRoot` (a rigid two-screen station: `StationChartPanelLeft` and `StationChartPanelRight` managed by `StationPanelNavigator`) and `StationQrPlacer` (Auto/QR/Manual placement + QR calibration offsets) plus a collapsible side panel (`ConnectionArrow` + `DatasetPanelMR`) for switching historical datasets.
4. **Stage 4 — Mixed Reality Configurable Panels (v0.9.2 / `MRScene.unity`, current target architecture)**:
   - Replaced the rigid two-screen `StationRoot` with a compact single-screen control hub `StationRoot2` (2 root pages: `PanelOverview` and `PanelPickPanels`).
   - Added `PanelPickPanelsController` + `CheckboxMetric` allowing operators to select up to **4 of 11** chart types and place each chart independently in physical space via the renamed `StationPlacer` (formerly `StationQrPlacer`).

> **Branch note for AI agents:** Always check `git status -sb` before assuming which stage is currently checked out. On `old-vr`, `Assets/5_FOR_MR/` and `BackendService/protocol.go` are absent; on the main MR branch, `5_FOR_MR/` is the primary working area.

---

## 3. Repository Layout

```text
Walcarka/
├── BackendService/                         Go HTTP / TCP / UDP backend
│   ├── main.go                             Starts TCP, UDP discovery, and HTTP (go-chi) goroutines
│   ├── tcp.go                              TCP server, per-client goroutine, CSV -> measurement stream
│   ├── protocol.go                         [MR branch] Message envelopes + 4-byte length framing
│   ├── discovery.go                        UDP broadcast discovery (port 9999)
│   ├── config/config.go                    Ports: HTTP 8080, TCP 8081, UDP 9999; static path
│   ├── handler/
│   │   ├── handler.go                      HTTP handlers (MR: /datasets, /csv/{id}; old-vr: /machine-state)
│   │   └── datasets.go                     [MR branch] DatasetStore: list/watch WalcarkaDuo_*.csv
│   └── static/                             WalcarkaDuo_*.csv process recordings
│
├── BackendPython/                          Python Flask plot server & performance analysis pipeline
│   ├── app.py                              Flask routes (/api/plots, /upload, /images) on port 5000
│   ├── generate_plots.py                   Generates static PNG charts from CSV via matplotlib/seaborn
│   ├── analyze_flow.py                     Benchmark analysis & comparison chart generator
│   ├── extract_event_csvs.py               Extracts per-event OVR Metrics slices using marker timestamps
│   ├── merge_event_markers.py              Merges Unity logger event markers with OVR Metrics CSVs
│   ├── data/                               Raw CSVs (WalcarkaDuo_*, chart_profiler_*, image_transfer_*)
│   └── metrics/
│       └── test_1/                         VR Q2 vs Q3 benchmark suite & analysis_results/
│           ├── analysis_common.py          Shared loader/aggregation helpers
│           ├── analyze_baseline.py         Baseline VR FPS, frame time proxy p50/p95/p99, CPU/GPU/RAM
│           ├── analyze_network.py          UDP_DISCOVERY, TCP_CONNECT, TCP_DATA_STREAM analysis
│           ├── analyze_png.py              PLOT_TEXTURE_DOWNLOAD & PLOT_TEXTURE_EMBED analysis
│           ├── analyze_live_vs_static.py   Live XCharts (TCP) vs static PNG (HTTP) comparison
│           └── analysis_results/           Generated summary CSVs and SVG figures
│
└── Walcarka_VR/
    └── Assets/
        ├── 0_WALCARKA/                     [VR] WalcarkaManager, WalcarkaProcessor, WalecRotator, WalcarkaProfiler
        ├── 1_BLACHA/                       [VR] BlachaInfo, InputsManager, TargetPositionFlip
        ├── 2_CONNECTION/                   ConnectionService (HTTP), ConnectionServiceModern (TCP/UDP),
        │                                   MainThreadDispatcher, ConnectionBenchmark
        ├── 3_ForUI/                        [VR] ChartManager, TableManager, PlotImageViewer, FPS tools
        ├── 5_FOR_MR/                       [MR branch — primary working area]
        │   ├── Scripts/
        │   │   ├── StationPlacer.cs                (formerly QR/StationQrPlacer.cs) Placement state machine
        │   │   ├── ConnectionServiceMR.cs          UDP discovery + framed TCP client + HTTP /datasets
        │   │   ├── StationDataBuffer.cs            Bounded 2,000-sample ring buffer + atomic dataset swap
        │   │   ├── ChartManagerMR.cs               XCharts rendering (11 chart types, 3 modes)
        │   │   ├── StationOverviewPanelMR.cs       8-tile live numeric overview panel
        │   │   ├── StationPanelNavigator.cs        Two-screen station navigation (overview / pick)
        │   │   ├── PanelPickPanelsController.cs    Chart selector (11 choices, max 4) + dynamic creation
        │   │   ├── CheckboxMetric.cs               Checkbox material & selection state
        │   │   ├── DatasetPanelMR.cs               Historical dataset selector & FollowLatest toggle
        │   │   ├── ConnectionArrow.cs              Connection status indicator & side-panel toggle
        │   │   └── ButtonCustom.cs / ButtonToggle.cs / ArrowClickFeedback.cs / Hidden.cs
        │   ├── Editor/
        │   │   ├── PanelSelectionSetup.cs          Menu: wire PanelPickPanels & StationRoot2 in MRScene
        │   │   ├── StationPlacementSetup.cs        Menu: wire controller/head/preview refs
        │   │   └── *Checks.cs                      Read-only validation checks (MRDataFlow, Placement, Selection)
        │   └── Prefabs/
        │       ├── StationRoot2.prefab             Active 2-screen MR control station (v0.9.2)
        │       ├── StationRoot.prefab              Legacy 2-panel static station (v0.8.2 — keep intact)
        │       ├── ConnectionPanel.prefab          Side panel for dataset switching
        │       ├── Charts/                         PanelPickPanels, CheckboxMetric, Panel0 (frame),
        │       │                                   PanelOverview + 11 chart prefabs
        │       └── Placement/
        │           ├── StationPlacementPreviewOne.prefab   Active single-panel preview (v0.9.2)
        │           └── StationPlacementPreview.prefab      Legacy two-panel preview (v0.8.2)
        └── Scenes/
            ├── MRScene.unity               Active Mixed Reality scene
            ├── Walcarka.unity              VR rolling mill prototype scene
            └── BasicScene.unity / SampleScene.unity
```

---

## 4. High-Level Data Flow & Network Protocol

### 4.1 Target MR Data Flow
```text
BackendService/static/WalcarkaDuo_*.csv
        │  UDP port 9999  — DISCOVER_BACKEND_SERVICE -> VR_SERVER_ACK:<name>:<tcpPort>
        │  HTTP port 8080 — GET /datasets (list available process recordings)
        │  TCP port 8081  — 4-byte Big-Endian length-prefixed JSON stream
        ▼
ConnectionServiceMR   (background TCP reader -> MainThreadDispatcher -> Unity main thread)
        │
        ▼
StationDataBuffer     (bounded ring buffer, 2,000 samples, atomic dataset swap on dataset_end)
        │
        ├──► ChartManagerMR          (up to 4 placed charts via XCharts, 11 types available)
        └──► StationOverviewPanelMR  (8 live numeric tiles on StationRoot2)
```

### 4.2 Discovery & TCP Framing
- **UDP Discovery (port `9999`)**: Client broadcasts `DISCOVER_BACKEND_SERVICE`; server replies unicast `VR_SERVER_ACK:<ServerName>:<PortTCP>` (e.g., `VR_SERVER_ACK:BackendService:8081`). Client extracts server IP from the UDP sender endpoint and TCP port from the payload.
- **TCP Framing**: Every frame is `[4-byte big-endian uint32 payload length][UTF-8 JSON payload]`. Max payload size in `protocol.go` is **64 KiB** (`65,536` bytes). Unity reverses the 4-byte length buffer on Little-Endian hosts before `BitConverter.ToUInt32`.

### 4.3 Protocol Message Envelopes (MR `protocol.go`)
| Direction | `type` | Key Fields |
|---|---|---|
| Client → Server | `subscribe` | `followLatest: bool`, `datasetId?: int`, `sendData?: bool` |
| Server → Client | `dataset_start` | `datasetId: int` |
| Server → Client | `measurement` | All `RollerData` fields |
| Server → Client | `dataset_end` | `datasetId: int`, `sampleCount: int` |
| Either | `ping` / `pong` | Constants defined; heartbeat not yet implemented |
| Server → Client | `error` | `message: string` |

### 4.4 `RollerData` Schema (must stay identical in Go and C#)
- **VR prototype (`old-vr`)**: `time`, `velocity`, `current`, `torque` (4 fields; streamed immediately on TCP connect without envelope).
- **MR application (`5_FOR_MR`)**: `time`, `velocity`, `current`, `torque`, `load`, `forceRight`, `forceLeft`, `positionRight`, `positionLeft`, `temperatureIn`, `temperatureOut` (11 fields).

---

## 5. Unity Client Architecture

### 5.1 Core Networking & Buffering
- **`MainThreadDispatcher.cs`** (`Assets/2_CONNECTION/`): Thread-safe `ConcurrentQueue<Action>` draining at most **32 actions or 2 ms per Unity `Update()`** so high-rate TCP ingestion cannot stall frame rendering.
- **`ConnectionServiceMR.cs`**: Runs UDP discovery, connects TCP with exponential backoff (`1 s -> 10 s`), fetches `AvailableDatasets` via `GET /datasets`, validates every incoming sample (`MRConnectionProtocol.IsValidSample`), and raises `OnDataReceived`, `OnConnectionStateChanged`, `OnDatasetStarted`, and `OnDatasetFinished(bool complete)`.
- **`StationDataBuffer.cs`**: Wraps a fixed-capacity ring buffer (`StationSampleHistory`, default **2,000 samples**). On `OnDatasetStarted`, routes incoming samples into a staging `incomingHistory`; on `OnDatasetFinished(true)`, atomically swaps it into `history` and raises `HistoryReset` (incomplete transfers are discarded without corrupting prior history). Computes derived metrics (`TotalForce`, `ForceDifference`, `PositionDifference`, `ForceImbalancePercent`).

### 5.2 Visualization & Station UI (`5_FOR_MR`)
- **`ChartManagerMR.cs`**: One instance per chart prefab root (`[DisallowMultipleComponent]`). Supports `ChartMode` (`Line`, `LatestBars`, `Scatter`), 15 `MetricType` values, multi-series overlays (`additionalSeries[]`), automatic NaN gap insertion (`gapThresholdSeconds`), and runtime TMP margin measurement. **Font sizes (50pt axis ticks, 40pt axis titles, 72pt chart titles) must not be reduced.**
- **`StationOverviewPanelMR.cs`**: Displays 8 numeric TMP tiles (`velocity`, `current`, `torque`, `load`, `totalForce`, `positionDifference`, `temperatureIn`, `temperatureOut`) plus oldest sample timestamp (`"Pomiar odbył się: HH:mm:ss.fff"`).
- **`StationRoot2.prefab` & `StationPanelNavigator.cs`**: Strictly **two root pages** (`overview` → `PanelOverview`, `pick` → `PanelPickPanels`) labeled `Panel N/2`. Calls `Canvas.ForceUpdateCanvases()` and `OVROverlayCanvas.SetFrameDirty()` in `RestorePageVisibility()` after placement.
- **`PanelPickPanelsController.cs` & `CheckboxMetric.cs`**: Exposes **11 chart choices** (`velocity`, `current`, `torque`, `driveLoad`, `operatingTimeline`, `relationships`, `rollingForce`, `forceBalance`, `rollerPosition`, `positionDifference`, `temperature`) with a hard cap of **`MaximumSelection = 4`** (`Max` TMP counter shows `N/4`, turns red at `4/4`). On `AcceptSelection()`, instantiates each selected chart under a scene-root `ChartPanel_<id>` (`localScale = Vector3.one`) with frame `Panel0.prefab` and the chart prefab as **siblings** (never parent the chart under the frame), computes `PlacementReference` at chart center, assigns GUID-based `BaseChart.chartName`, binds `StationDataBuffer`, and queues `PanelTarget` objects in `StationPlacer`.
- **`ConnectionArrow.cs` & `DatasetPanelMR.cs`**: Collapsible side panel toggled by a color-coded status arrow (`Disconnected` / `Connecting` / `Connected`). Lets operators browse historical datasets (`PreviousDataset`, `NextDataset`), pause/resume `FollowLatest` (`autoSend`), and refresh/select recordings from the backend.

### 5.3 Spatial Placement (`StationPlacer.cs`, formerly `StationQrPlacer.cs`)
- **Single owner of all transform movement** for `stationRoot` and placed chart panels.
- **Modes (`PlacementMode`)**: `QR = 0`, `Manual = 1`, `Auto = 2`. `SelectAutomaticMode()` resolves Editor / Quest 1 / Quest 2 / Quest Pro → `Manual`; Quest 3 / 3S with `mruk.QRCodeTrackingSupported` → `QR`.
- **States (`PlacementState`)**: `Idle`, `Placing`, `AwaitingTriggerRelease`, `Placed`, `ScanningQr`, `DetectingMode`.
- **QR Placement**: Requests `ScenePermission`, enables `MRUK` `QRCodeTrackingEnabled`, matches `MRUKTrackable` where `TrackableType == QRCode` and `MarkerPayloadString == expectedPayload` (`"Walcarka"`), applies `positionOffset` / `rotationOffsetEuler` in QR-local space.
- **Manual Placement & Chart Queue**: Left `X` starts/restarts manual placement; left `Y` starts QR scanning; left thumbstick Y adjusts distance (`minDistance`–`maxDistance`), X adjusts yaw (`userYaw`); left `PrimaryIndexTrigger` uses two-stage arm/lock/release confirmation (`Placing` → `AwaitingTriggerRelease` → `Placed`); right `B` cancels and restores prior `ConfirmedPose`. During `BeginPanelPlacement(targets)` (1–4 panels), `StationPlacer` clones `StationPlacementPreviewOne` (`LeftPanelPreview` child) and temporarily suspends all `RayInteractable` components on `stationRoot`.

### 5.4 VR Prototype Modules (`old-vr` / `Walcarka.unity`)
- **`WalcarkaManager.cs`**: Controls `rollerSpeed`, `rollerGap`, `powerOn`, and **Deformation Scale** (`deformationScale`, default `2.0`) which uniformly scales roller gap (`SetRollers`), workpiece dimensions (`BlachaInfo`), and visual roller rotation (`WalecRotator`) for VR legibility.
- **`WalcarkaProcessor.cs`**: Trigger-driven rolling simulation (`OnTriggerEnter` → `Stabilize` → `RecalculatePoints` → `Roll` → `End`). Computes post-rolling billet length from constant volume ($V = L_1 W_1 T_1$, $L_2 = V / (W_1 T_2)$) and linearly interpolates Y/Z scale (`Vector3.Lerp`) without FEM mesh deformation, replaying telemetric speeds in `FixedUpdate`.
- **`BlachaInfo.cs`**: Tracks real-world billet dimensions (`realWidth`, `realThickness`, `realLength`) in millimeters on a floating TMP label and handles respawn.
- **`ChartManager.cs` & `PlotImageViewer.cs`**: Early XCharts line charts (3 metrics: `Velocity`, `Current`, `Torque`) with built-in per-frame CPU/memory profiler (`chart_profiler_results.csv`), contrasted against HTTP PNG downloads from `BackendPython` (`DownloadPlotImageAsync` → `RawImage`).

---

## 6. Python Analytics & Benchmarking (`BackendPython/`)

- **Flask Plot Server (`app.py`, port `5000`)**: Experimental server used in the VR prototype to render Matplotlib/Seaborn PNGs from CSV (`/api/plots?filename=...`). Superseded by native TCP + XCharts in MR due to higher memory (`PSS` +176–220 MB), lack of real-time interactivity, and external server dependency.
- **OVR Metrics Evaluation Pipeline (`metrics/test_1/`)**:
  - Combines Meta **OVR Metrics Tool** 1 Hz system logs with Unity millisecond event markers (`extract_event_csvs.py`, `merge_event_markers.py`).
  - Evaluates Meta Quest 2 vs Meta Quest 3 (5 GHz Wi-Fi, 3 series each) across four suites: `baseline` (FPS, sampled `1000/FPS` frame-time proxy `p50/p95/p99`, CPU/GPU, RAM), `network` (`UDP_DISCOVERY`, `TCP_CONNECT`, `TCP_DATA_STREAM`), `png` (`PLOT_TEXTURE_DOWNLOAD`, `PLOT_TEXTURE_EMBED`), and `live_vs_static` (TCP XCharts vs HTTP PNG).
  - **Key methodology note**: In Q3 extracted OVR event CSVs, certain `start_ms` markers align to 1-second boundaries (`X000 ms`), which can produce artificial duration outliers (e.g., `653 ms` in `UDP_DISCOVERY` or `1000 ms` in `PLOT_TEXTURE_DOWNLOAD`).

---

## 7. Known Issues, Platform Notes & Open TODOs

- **Quest Link / Unity Editor & Quest 2**: Always fall back to `Manual` placement (no native QR tracking).
- **Quest 3 / 3S standalone**: Supports QR placement via MRUK; requires Android Spatial Data (`ScenePermission`).
- **Platform lifecycle issues**: `XR_ERROR_HANDLE_INVALID` on MRUK shutdown and occasional D3D12 Unity Editor crashes are platform/SDK lifecycle issues, not station script bugs.
- **BackendService TODOs**: Implement CSV upload + validation HTTP endpoint triggering `datasets.Refresh()`; implement `ping`/`pong` heartbeats and TCP read/write deadlines; optionally persist dataset IDs across restarts.
- **Unity Overview Panel TODOs**: Add Last / Min / Max / Mean display modes, dataset datetime/duration/sample count, peak current/torque, and full-dataset statistics beyond the 2,000-sample ring limit.

---

## 8. Collaboration Rules for AI Agents

1. **Do not launch Unity, compile, run tests, or verify builds** unless explicitly requested. Mark all C# edits as unverified; headset validation is performed by the user.
2. **Make the smallest possible change**: Edit only what is strictly necessary for the task; never refactor unrelated scripts.
3. **Preserve authored scene objects, prefabs, and YAML**: Do not delete or reactivate legacy assets (`StationRoot`, `StationChartPanel`, `StationPlacementPreview`). Prefer script edits over mechanical prefab YAML rewrites.
4. **Enforce core MR invariants**:
   - `StationPlacer` is the **only** script allowed to move `stationRoot` and placed chart roots.
   - Manual yaw adjustments must never mutate QR calibration offsets.
   - Frame `Panel0.prefab` and chart prefabs must remain **siblings** under `ChartPanel_<id>` (`localScale = Vector3.one`).
   - Keep exactly **2** root pages on `StationRoot2` (`Panel N/2`), max **4** selectable charts (`Max` TMP `N/4`, red at 4/4).
   - Never use `StationPlacer.Status` / `instructionText` as chart descriptions; do not add description text under charts.
   - Preserve chart font sizes (`50pt` ticks, `40pt` axis titles, `72pt` chart titles) and keep `StationDataBuffer` independent of chart visibility.
5. **Run Editor setup menus (`Tools/Walcarka/...`) only when explicitly rewiring**; run read-only `*Checks` scripts before structural edits when working in Unity.
