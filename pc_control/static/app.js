(() => {
  const urlParams = new URLSearchParams(window.location.search);
  const urlToken = urlParams.get("token");
  if (urlToken) {
    sessionStorage.setItem("pc_control_token", urlToken);
    urlParams.delete("token");
    const cleanUrl = window.location.pathname + (urlParams.toString() ? `?${urlParams}` : "");
    window.history.replaceState({}, "", cleanUrl);
  }

  let authToken = sessionStorage.getItem("pc_control_token") || "";
  let currentTab = "overview";
  let inputLocked = false;
  let audioMuted = false;
  let captureRect = { left: 0, top: 0, width: 1920, height: 1080 };
  let screenTimer = null;
  let dragStart = null;
  let currentDir = "";
  let parentDir = null;
  let autoSubTab = "services";
  let brightnessLoaded = false;
  const cpuHistory = [];
  const ramHistory = [];

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function toast(message, kind = "info") {
    const box = $("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (authToken) headers.set("X-Auth-Token", authToken);
    if (options.json !== undefined) {
      headers.set("Content-Type", "application/json");
      options.body = JSON.stringify(options.json);
      delete options.json;
    }
    const res = await fetch(path, { ...options, headers });
    const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (!res.ok || data.ok === false) {
      if (res.status === 401) {
        $("statusBadge").textContent = "Auth Required";
        $("statusBadge").className = "badge danger";
      }
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    $("statusBadge").textContent = inputLocked ? "Input Locked" : "Connected";
    $("statusBadge").className = inputLocked ? "badge warn" : "badge";
    return data;
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    let val = bytes;
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i++;
    }
    return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function formatUptime(sec) {
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    return `${d}d ${h}h ${m}m`;
  }

  function renderSparkline(svgId, values, color) {
    const svg = $(svgId);
    if (!svg) return;
    const pts = values.slice(-30);
    if (pts.length < 2) {
      svg.innerHTML = "";
      return;
    }
    const w = 240;
    const h = 44;
    const coords = pts.map((v, idx) => {
      const x = (idx / (pts.length - 1)) * w;
      const y = h - (Math.max(0, Math.min(100, v)) / 100) * (h - 6) - 3;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    svg.innerHTML = `<polyline fill="none" stroke="${color}" stroke-width="2" points="${coords.join(" ")}" />`;
  }

  function updateLockButton(locked) {
    inputLocked = Boolean(locked);
    const btn = $("btnInputLock");
    btn.textContent = inputLocked ? "Input: LOCKED" : "Input: Unlocked";
    btn.className = inputLocked ? "btn btn-locked" : "btn btn-outline";
    $("statusBadge").textContent = inputLocked ? "Input Locked" : "Connected";
    $("statusBadge").className = inputLocked ? "badge warn" : "badge";
  }

  function updateAudioUi(audio) {
    if (!audio || !audio.supported) {
      $("volumeVal").textContent = "N/A";
      $("volumeSlider").disabled = true;
      $("btnMuteToggle").disabled = true;
      return;
    }
    $("volumeSlider").disabled = false;
    $("btnMuteToggle").disabled = false;
    audioMuted = Boolean(audio.muted);
    $("volumeSlider").value = audio.volume;
    $("volumeVal").textContent = `${audio.volume}%`;
    $("btnMuteToggle").textContent = audioMuted ? "Unmute" : "Mute";
    $("btnMuteToggle").className = audioMuted ? "btn btn-locked btn-sm" : "btn btn-outline btn-sm";
  }

  // --- Navigation ---
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      currentTab = btn.dataset.tab;
      $(`tab-${currentTab}`).classList.add("active");
      $("pageTitle").textContent = btn.textContent.trim();

      stopScreenPolling();
      if (currentTab === "screen") {
        loadMonitors();
        captureScreen();
        startScreenPolling();
      } else if (currentTab === "windows") {
        refreshWindows();
      } else if (currentTab === "automation") {
        loadMacros();
        refreshAutomationList();
      } else if (currentTab === "files" && !currentDir) {
        loadLocations();
        loadFiles();
      } else if (currentTab === "terminal") {
        loadHistory();
      }
    });
  });

  // --- Overview, Hardware & Processes ---
  async function loadBrightnessOnce() {
    if (brightnessLoaded) return;
    brightnessLoaded = true;
    try {
      const { display } = await api("/api/display/brightness");
      if (display.supported) {
        $("brightnessSlider").disabled = false;
        $("brightnessSlider").value = display.brightness;
        $("brightnessVal").textContent = `${display.brightness}%`;
        $("brightnessNote").textContent = `Controlled via ${display.backend}`;
      } else {
        $("brightnessSlider").disabled = true;
        $("brightnessVal").textContent = "N/A";
        $("brightnessNote").textContent = "Monitor brightness control unavailable on this display";
      }
    } catch {
      $("brightnessNote").textContent = "Display brightness unavailable";
    }
  }

  async function refreshOverview() {
    try {
      const { data } = await api("/api/system/overview");
      $("hostLabel").textContent = data.hostname;
      $("osLabel").textContent = data.os;
      $("uptimeLabel").textContent = formatUptime(data.uptime_seconds);
      updateLockButton(data.input_locked);
      updateAudioUi(data.audio);
      loadBrightnessOnce();

      $("cpuPct").textContent = `${data.cpu_percent}%`;
      $("cpuBar").style.width = `${data.cpu_percent}%`;
      $("cpuMeta").textContent = `${data.cpu_count} logical cores`;
      cpuHistory.push(data.cpu_percent);
      renderSparkline("cpuSpark", cpuHistory, "#4f8cff");

      $("ramPct").textContent = `${data.memory.percent}%`;
      $("ramBar").style.width = `${data.memory.percent}%`;
      $("ramMeta").textContent = `${formatBytes(data.memory.used_bytes)} / ${formatBytes(data.memory.total_bytes)}`;
      ramHistory.push(data.memory.percent);
      renderSparkline("ramSpark", ramHistory, "#2dd4bf");

      $("diskCount").textContent = `${data.disks.length} drives`;
      $("disksList").innerHTML = data.disks
        .map(
          (d) => `
          <div class="disk-row">
            <div class="disk-row-top">
              <strong>${escapeHtml(d.drive)} (${escapeHtml(d.label)})</strong>
              <span class="muted">${formatBytes(d.free_bytes)} free / ${formatBytes(d.total_bytes)} (${d.percent}%)</span>
            </div>
            <div class="progress" style="margin:0"><div class="progress-fill warn" style="width:${d.percent}%"></div></div>
          </div>`
        )
        .join("");

      const bat = data.battery || {};
      if (bat.present) {
        $("batteryBadge").textContent = `${bat.percent}% ${bat.plugged_in ? "(Plugged In)" : "(Battery)"}`;
      } else {
        $("batteryBadge").textContent = "AC Desktop";
      }

      const net = data.network || {};
      $("lanIpVal").textContent = (net.lan_ips && net.lan_ips.join(", ")) || "None";
      $("ssidVal").textContent = net.ssid || "Ethernet / N/A";
      $("netSpeedVal").textContent = `↓ ${net.rx_kbps || 0} KB/s • ↑ ${net.tx_kbps || 0} KB/s`;

      const gpus = data.gpus || [];
      if (gpus.length) {
        const g = gpus[0];
        $("gpuVal").textContent = g.util_percent !== undefined
          ? `${g.name} (${g.util_percent}%, ${g.temp_c}°C)`
          : g.name;
      } else {
        $("gpuVal").textContent = "Standard Display";
      }

      if (!$("procSearch").value.trim()) {
        renderProcesses(data.top_processes);
      } else {
        await refreshProcesses();
      }
    } catch {
      if (currentTab === "overview") {
        $("statusBadge").textContent = "Disconnected";
        $("statusBadge").className = "badge danger";
      }
    }
  }

  $("volumeSlider").addEventListener("change", async () => {
    try {
      const { audio } = await api("/api/audio", {
        method: "POST",
        json: { volume: Number($("volumeSlider").value) },
      });
      updateAudioUi(audio);
      toast(`Volume set to ${audio.volume}%`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnMuteToggle").addEventListener("click", async () => {
    try {
      const { audio } = await api("/api/audio", {
        method: "POST",
        json: { muted: !audioMuted },
      });
      updateAudioUi(audio);
      toast(audio.muted ? "Audio muted" : "Audio unmuted", "info");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("brightnessSlider").addEventListener("change", async () => {
    const val = Number($("brightnessSlider").value);
    try {
      const { display } = await api("/api/display/brightness", {
        method: "POST",
        json: { brightness: val },
      });
      $("brightnessVal").textContent = `${display.brightness}%`;
      toast(`Brightness set to ${display.brightness}%`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  async function refreshProcesses() {
    const q = $("procSearch").value.trim();
    const { processes } = await api(`/api/system/processes?limit=80&search=${encodeURIComponent(q)}`);
    renderProcesses(processes);
  }

  function renderProcesses(procs) {
    $("procTableBody").innerHTML = procs
      .map(
        (p) => `
        <tr>
          <td>${p.pid}</td>
          <td>${escapeHtml(p.name)}</td>
          <td>${p.threads}</td>
          <td>${p.memory_mb} MB</td>
          <td class="right">
            <button class="btn btn-danger-outline btn-sm" data-kill-pid="${p.pid}" data-kill-name="${escapeHtml(p.name)}">End</button>
          </td>
        </tr>`
      )
      .join("");
  }

  $("procTableBody").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-kill-pid]");
    if (!btn) return;
    const pid = Number(btn.dataset.killPid);
    const name = btn.dataset.killName;
    if (!confirm(`Terminate process "${name}" (PID ${pid})?`)) return;
    try {
      await api("/api/system/processes/kill", { method: "POST", json: { pid } });
      toast(`Terminated ${name} (PID ${pid})`, "success");
      refreshProcesses();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnRefreshProcs").addEventListener("click", () => refreshProcesses().catch((e) => toast(e.message, "error")));
  $("procSearch").addEventListener("input", () => refreshProcesses().catch(() => {}));

  // --- Screen, Input & Clipboard ---
  async function loadMonitors() {
    try {
      const { monitors } = await api("/api/screen/monitors");
      const current = $("monitorSelect").value;
      const opts = [
        '<option value="primary">Primary Display</option>',
        '<option value="virtual">All Displays (Virtual)</option>',
        ...monitors.map(
          (m) => `<option value="${m.index}">Monitor ${m.index + 1} (${m.width}x${m.height}${m.is_primary ? " Primary" : ""})</option>`
        ),
      ];
      $("monitorSelect").innerHTML = opts.join("");
      if ([...$("monitorSelect").options].some((o) => o.value === current)) {
        $("monitorSelect").value = current;
      }
    } catch {}
  }

  async function captureScreen() {
    try {
      const scale = $("screenScale").value;
      const monitor = $("monitorSelect").value;
      const headers = new Headers();
      if (authToken) headers.set("X-Auth-Token", authToken);
      const res = await fetch(
        `/api/screen/capture?scale=${scale}&monitor=${encodeURIComponent(monitor)}&t=${Date.now()}`,
        { headers }
      );
      if (!res.ok) throw new Error(`Capture failed (${res.status})`);
      const capLeft = Number(res.headers.get("X-Capture-Left")) || 0;
      const capTop = Number(res.headers.get("X-Capture-Top")) || 0;
      const capWidth = Number(res.headers.get("X-Capture-Width")) || Number(res.headers.get("X-Screen-Width")) || 1920;
      const capHeight = Number(res.headers.get("X-Capture-Height")) || Number(res.headers.get("X-Screen-Height")) || 1080;
      const cx = res.headers.get("X-Cursor-X");
      const cy = res.headers.get("X-Cursor-Y");
      captureRect = { left: capLeft, top: capTop, width: capWidth, height: capHeight };
      $("screenMeta").textContent = `${capWidth}x${capHeight} (Cursor: ${cx}, ${cy})`;

      const blob = await res.blob();
      const prevUrl = $("screenImg").dataset.blobUrl;
      const url = URL.createObjectURL(blob);
      $("screenImg").src = url;
      $("screenImg").dataset.blobUrl = url;
      if (prevUrl) URL.revokeObjectURL(prevUrl);
    } catch (err) {
      $("screenMeta").textContent = err.message;
    }
  }

  function startScreenPolling() {
    stopScreenPolling();
    const intervalMs = Number($("screenAuto").value);
    if (intervalMs > 0) {
      screenTimer = setInterval(() => {
        if (currentTab === "screen") captureScreen();
      }, intervalMs);
    }
  }

  function stopScreenPolling() {
    if (screenTimer) {
      clearInterval(screenTimer);
      screenTimer = null;
    }
  }

  function mapImgCoords(clientX, clientY) {
    const rect = $("screenImg").getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const x = Math.round(captureRect.left + ((clientX - rect.left) / rect.width) * captureRect.width);
    const y = Math.round(captureRect.top + ((clientY - rect.top) / rect.height) * captureRect.height);
    return { x, y };
  }

  $("btnSnapScreen").addEventListener("click", captureScreen);
  $("screenScale").addEventListener("change", captureScreen);
  $("monitorSelect").addEventListener("change", captureScreen);
  $("screenAuto").addEventListener("change", startScreenPolling);

  $("screenImg").addEventListener("mousedown", (e) => {
    if ($("clickMode").value === "drag") {
      dragStart = mapImgCoords(e.clientX, e.clientY);
    }
  });

  $("screenImg").addEventListener("mouseup", async (e) => {
    if ($("clickMode").value === "drag" && dragStart) {
      const end = mapImgCoords(e.clientX, e.clientY);
      const start = dragStart;
      dragStart = null;
      if (!end) return;
      try {
        await api("/api/input/mouse/drag", {
          method: "POST",
          json: { x1: start.x, y1: start.y, x2: end.x, y2: end.y, button: "left" },
        });
        toast(`Dragged (${start.x},${start.y}) -> (${end.x},${end.y})`, "success");
        setTimeout(captureScreen, 150);
      } catch (err) {
        toast(err.message, "error");
      }
    }
  });

  $("screenImg").addEventListener("click", async (e) => {
    const mode = $("clickMode").value;
    if (mode === "drag") return;
    const pos = mapImgCoords(e.clientX, e.clientY);
    if (!pos) return;
    try {
      if (mode === "move") {
        await api("/api/input/mouse/move", { method: "POST", json: pos });
      } else {
        const [button, clicks] = mode.split("-");
        await api("/api/input/mouse/click", {
          method: "POST",
          json: { ...pos, button, clicks: Number(clicks) },
        });
      }
      toast(`Mouse ${mode} at (${pos.x}, ${pos.y})`, "success");
      setTimeout(captureScreen, 150);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Direct keyboard capture when viewport is focused
  $("screenViewport").addEventListener("keydown", async (e) => {
    if (!$("directKeyToggle").checked) return;
    e.preventDefault();
    const specialMap = {
      Enter: "enter",
      Backspace: "backspace",
      Tab: "tab",
      Escape: "esc",
      Delete: "delete",
      ArrowUp: "up",
      ArrowDown: "down",
      ArrowLeft: "left",
      ArrowRight: "right",
      Home: "home",
      End: "end",
      PageUp: "pageup",
      PageDown: "pagedown",
    };
    try {
      if (e.ctrlKey || e.altKey || e.metaKey) {
        const chord = [];
        if (e.ctrlKey) chord.push("ctrl");
        if (e.altKey) chord.push("alt");
        if (e.metaKey) chord.push("win");
        const base = specialMap[e.key] || e.key.toLowerCase();
        if (!["control", "alt", "shift", "meta"].includes(base)) {
          chord.push(base);
          await api("/api/input/keyboard/hotkey", { method: "POST", json: { keys: chord } });
        }
      } else if (specialMap[e.key]) {
        await api("/api/input/keyboard/hotkey", { method: "POST", json: { keys: [specialMap[e.key]] } });
      } else if (e.key.length === 1) {
        await api("/api/input/keyboard/type", { method: "POST", json: { text: e.key } });
      }
      setTimeout(captureScreen, 120);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnScrollUp").addEventListener("click", async () => {
    try {
      await api("/api/input/mouse/scroll", { method: "POST", json: { delta: 240 } });
      setTimeout(captureScreen, 150);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnScrollDown").addEventListener("click", async () => {
    try {
      await api("/api/input/mouse/scroll", { method: "POST", json: { delta: -240 } });
      setTimeout(captureScreen, 150);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnTypeSend").addEventListener("click", async () => {
    const text = $("typeInput").value;
    if (!text) return;
    try {
      await api("/api/input/keyboard/type", { method: "POST", json: { text } });
      if ($("typeSendEnter").checked) {
        await api("/api/input/keyboard/hotkey", { method: "POST", json: { keys: ["enter"] } });
      }
      toast("Text sent to active window", "success");
      $("typeInput").value = "";
      setTimeout(captureScreen, 150);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  async function triggerHotkey(spec) {
    const keys = spec.split("+").map((k) => k.trim()).filter(Boolean);
    if (!keys.length) return;
    try {
      await api("/api/input/keyboard/hotkey", { method: "POST", json: { keys } });
      toast(`Sent hotkey: ${keys.join("+")}`, "success");
      setTimeout(captureScreen, 180);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("hotkeyGrid").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-keys]");
    if (btn) triggerHotkey(btn.dataset.keys);
  });

  $("btnSendCustomHotkey").addEventListener("click", () => {
    triggerHotkey($("customHotkey").value);
  });

  // Two-Way Clipboard
  $("btnClipRead").addEventListener("click", async () => {
    try {
      const { text } = await api("/api/clipboard");
      $("clipInput").value = text;
      toast("Pulled PC clipboard", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnClipWrite").addEventListener("click", async () => {
    try {
      const res = await api("/api/clipboard", { method: "POST", json: { text: $("clipInput").value } });
      toast(`Copied ${res.copied_chars} chars to PC clipboard`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // --- Apps & Windows ---
  async function refreshWindows() {
    try {
      const { windows, presets } = await api("/api/windows");
      $("presetsGrid").innerHTML = presets
        .map((p) => `<button class="preset-btn" data-preset="${escapeHtml(p.id)}">${escapeHtml(p.label)}</button>`)
        .join("");

      $("windowsTableBody").innerHTML = windows
        .map((w) => {
          const states = [];
          if (w.is_foreground) states.push("Active");
          if (w.is_minimized) states.push("Minimized");
          if (w.is_maximized) states.push("Maximized");
          return `
            <tr>
              <td><strong>${escapeHtml(w.title)}</strong></td>
              <td>${escapeHtml(w.process_name || `PID ${w.pid}`)}</td>
              <td>${w.width}x${w.height}</td>
              <td>${escapeHtml(states.join(", ") || "Normal")}</td>
              <td class="right">
                <div class="panel-tools" style="justify-content:flex-end">
                  <button class="btn btn-outline btn-sm" data-win-act="focus" data-hwnd="${w.hwnd}">Focus</button>
                  <button class="btn btn-outline btn-sm" data-win-act="minimize" data-hwnd="${w.hwnd}">Min</button>
                  <button class="btn btn-outline btn-sm" data-win-act="maximize" data-hwnd="${w.hwnd}">Max</button>
                  <button class="btn btn-outline btn-sm" data-win-act="restore" data-hwnd="${w.hwnd}">Restore</button>
                  <button class="btn btn-danger-outline btn-sm" data-win-act="close" data-hwnd="${w.hwnd}">Close</button>
                </div>
              </td>
            </tr>`;
        })
        .join("");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("presetsGrid").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    try {
      const res = await api("/api/apps/launch", { method: "POST", json: { target: btn.dataset.preset } });
      toast(`Launched ${res.launched}`, "success");
      setTimeout(refreshWindows, 400);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnLaunchCustom").addEventListener("click", async () => {
    const target = $("customAppInput").value.trim();
    if (!target) return;
    try {
      const res = await api("/api/apps/launch", { method: "POST", json: { target } });
      toast(`Launched ${res.launched}`, "success");
      setTimeout(refreshWindows, 400);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("windowsTableBody").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-win-act]");
    if (!btn) return;
    const hwnd = Number(btn.dataset.hwnd);
    const action = btn.dataset.winAct;
    try {
      await api("/api/windows/control", { method: "POST", json: { hwnd, action } });
      toast(`Window ${action} sent`, "success");
      setTimeout(refreshWindows, 250);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnRefreshWindows").addEventListener("click", refreshWindows);

  // --- Macros, Services, Startup & Tasks ---
  async function loadMacros() {
    try {
      const { macros } = await api("/api/macros");
      $("macrosGrid").innerHTML = macros
        .map(
          (m) => `
          <div class="macro-card">
            <h4>${escapeHtml(m.name)}</h4>
            <p>${escapeHtml(m.description || `${m.steps.length} step(s)`)}</p>
            <div class="row-between">
              <button class="btn btn-primary btn-sm" data-run-macro="${escapeHtml(m.id)}">Run Macro</button>
              <button class="btn btn-danger-outline btn-sm" data-del-macro="${escapeHtml(m.id)}">Delete</button>
            </div>
          </div>`
        )
        .join("");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("macrosGrid").addEventListener("click", async (e) => {
    const runBtn = e.target.closest("[data-run-macro]");
    if (runBtn) {
      try {
        const res = await api("/api/macros/run", { method: "POST", json: { id: runBtn.dataset.runMacro } });
        toast(`Executed "${res.name}" (${res.steps_executed} steps)`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
      return;
    }
    const delBtn = e.target.closest("[data-del-macro]");
    if (delBtn) {
      if (!confirm("Delete this macro?")) return;
      try {
        await api("/api/macros/delete", { method: "POST", json: { id: delBtn.dataset.delMacro } });
        toast("Macro deleted", "info");
        loadMacros();
      } catch (err) {
        toast(err.message, "error");
      }
    }
  });

  $("btnNewMacro").addEventListener("click", () => $("macroModal").classList.remove("hidden"));
  $("btnCloseMacro").addEventListener("click", () => $("macroModal").classList.add("hidden"));
  $("btnSaveMacro").addEventListener("click", async () => {
    try {
      const steps = JSON.parse($("macroStepsJson").value);
      await api("/api/macros/save", {
        method: "POST",
        json: {
          name: $("macroName").value,
          description: $("macroDesc").value,
          steps,
        },
      });
      $("macroModal").classList.add("hidden");
      $("macroName").value = "";
      $("macroDesc").value = "";
      toast("Macro saved", "success");
      loadMacros();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  async function refreshAutomationList() {
    const q = $("autoSearch").value.trim();
    const head = $("autoTableHead");
    const body = $("autoTableBody");
    $("svcStatusFilter").style.display = autoSubTab === "services" ? "" : "none";

    try {
      if (autoSubTab === "services") {
        head.innerHTML = "<tr><th>Display Name</th><th>Service</th><th>Status</th><th>Start Type</th><th class='right'>Controls</th></tr>";
        const st = $("svcStatusFilter").value;
        const { services } = await api(`/api/services?search=${encodeURIComponent(q)}&status=${encodeURIComponent(st)}`);
        body.innerHTML = services
          .map(
            (s) => `
            <tr>
              <td><strong>${escapeHtml(s.display_name)}</strong></td>
              <td class="muted">${escapeHtml(s.name)}</td>
              <td><span class="badge ${s.status === "Running" ? "" : "warn"}">${escapeHtml(s.status)}</span></td>
              <td>${escapeHtml(s.start_type)}</td>
              <td class="right">
                <div class="panel-tools" style="justify-content:flex-end">
                  <button class="btn btn-outline btn-sm" data-svc-act="start" data-svc="${escapeHtml(s.name)}">Start</button>
                  <button class="btn btn-outline btn-sm" data-svc-act="restart" data-svc="${escapeHtml(s.name)}">Restart</button>
                  <button class="btn btn-danger-outline btn-sm" data-svc-act="stop" data-svc="${escapeHtml(s.name)}">Stop</button>
                </div>
              </td>
            </tr>`
          )
          .join("");
      } else if (autoSubTab === "startup") {
        head.innerHTML = "<tr><th>Name</th><th>Source</th><th>Command / Path</th></tr>";
        const { items } = await api("/api/startup");
        const filtered = q ? items.filter((i) => i.name.toLowerCase().includes(q.toLowerCase()) || i.command.toLowerCase().includes(q.toLowerCase())) : items;
        body.innerHTML = filtered
          .map(
            (i) => `
            <tr>
              <td><strong>${escapeHtml(i.name)}</strong></td>
              <td>${escapeHtml(i.source)}</td>
              <td class="muted" style="font-family:var(--mono);font-size:12px">${escapeHtml(i.command)}</td>
            </tr>`
          )
          .join("");
      } else {
        head.innerHTML = "<tr><th>Task Name</th><th>Next Run</th><th>Status</th><th class='right'>Action</th></tr>";
        const { tasks } = await api(`/api/tasks?search=${encodeURIComponent(q)}`);
        body.innerHTML = tasks
          .map(
            (t) => `
            <tr>
              <td style="font-family:var(--mono);font-size:12px">${escapeHtml(t.name)}</td>
              <td class="muted">${escapeHtml(t.next_run)}</td>
              <td>${escapeHtml(t.status)}</td>
              <td class="right">
                <button class="btn btn-outline btn-sm" data-run-task="${escapeHtml(t.name)}">Run Now</button>
              </td>
            </tr>`
          )
          .join("");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  document.querySelectorAll("[data-auto-sub]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-auto-sub]").forEach((b) => b.classList.remove("active-chip"));
      btn.classList.add("active-chip");
      autoSubTab = btn.dataset.autoSub;
      refreshAutomationList();
    });
  });

  $("autoSearch").addEventListener("input", () => refreshAutomationList());
  $("svcStatusFilter").addEventListener("change", () => refreshAutomationList());
  $("btnRefreshAuto").addEventListener("click", () => refreshAutomationList());

  $("autoTableBody").addEventListener("click", async (e) => {
    const svcBtn = e.target.closest("[data-svc-act]");
    if (svcBtn) {
      const name = svcBtn.dataset.svc;
      const action = svcBtn.dataset.svcAct;
      try {
        await api("/api/services/control", { method: "POST", json: { name, action } });
        toast(`Service ${name}: ${action} succeeded`, "success");
        refreshAutomationList();
      } catch (err) {
        toast(err.message, "error");
      }
      return;
    }
    const taskBtn = e.target.closest("[data-run-task]");
    if (taskBtn) {
      try {
        await api("/api/tasks/run", { method: "POST", json: { name: taskBtn.dataset.runTask } });
        toast(`Triggered task ${taskBtn.dataset.runTask}`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    }
  });

  // --- File Explorer ---
  async function loadLocations() {
    try {
      const { locations } = await api("/api/files/locations");
      $("locationsBar").innerHTML = locations
        .map((loc) => `<button class="chip" data-loc="${escapeHtml(loc.path)}">${escapeHtml(loc.label)}</button>`)
        .join("");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function loadFiles(path = "") {
    try {
      const query = path ? `?path=${encodeURIComponent(path)}` : "";
      const data = await api(`/api/files/list${query}`);
      currentDir = data.current;
      parentDir = data.parent;
      $("filePathInput").value = currentDir;

      $("filesTableBody").innerHTML = data.entries
        .map((item) => {
          const encodedPath = escapeHtml(item.path);
          return `
            <tr>
              <td>
                ${
                  item.is_dir
                    ? `<button class="btn btn-outline btn-sm" data-open-dir="${encodedPath}">[DIR] ${escapeHtml(item.name)}</button>`
                    : `<span>${escapeHtml(item.name)}</span>`
                }
              </td>
              <td>${item.is_dir ? "Folder" : "File"}</td>
              <td>${item.is_dir ? "--" : formatBytes(item.size)}</td>
              <td class="muted">${new Date(item.modified).toLocaleString()}</td>
              <td class="right">
                <div class="panel-tools" style="justify-content:flex-end">
                  ${!item.is_dir ? `<button class="btn btn-outline btn-sm" data-preview="${encodedPath}">Preview</button>` : ""}
                  ${!item.is_dir ? `<button class="btn btn-outline btn-sm" data-download="${encodedPath}">Download</button>` : ""}
                  <button class="btn btn-outline btn-sm" data-rename="${encodedPath}" data-oldname="${escapeHtml(item.name)}">Rename</button>
                  <button class="btn btn-danger-outline btn-sm" data-delete="${encodedPath}" data-name="${escapeHtml(item.name)}">Delete</button>
                </div>
              </td>
            </tr>`;
        })
        .join("");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("locationsBar").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-loc]");
    if (chip) loadFiles(chip.dataset.loc);
  });

  $("btnFileUp").addEventListener("click", () => {
    if (parentDir) loadFiles(parentDir);
  });
  $("btnFileGo").addEventListener("click", () => loadFiles($("filePathInput").value));
  $("filePathInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadFiles($("filePathInput").value);
  });

  $("btnNewFolder").addEventListener("click", async () => {
    const name = prompt("New folder name:");
    if (!name) return;
    try {
      await api("/api/files/mkdir", { method: "POST", json: { parent: currentDir, name } });
      toast("Folder created", "success");
      loadFiles(currentDir);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("fileUploadInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !currentDir) return;
    try {
      const headers = new Headers();
      if (authToken) headers.set("X-Auth-Token", authToken);
      const url = `/api/files/upload?dir=${encodeURIComponent(currentDir)}&filename=${encodeURIComponent(file.name)}`;
      const res = await fetch(url, { method: "POST", headers, body: file });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Upload failed");
      toast(`Uploaded ${file.name}`, "success");
      loadFiles(currentDir);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      e.target.value = "";
    }
  });

  $("btnOpenExplorer").addEventListener("click", async () => {
    if (!currentDir) return;
    try {
      await api("/api/files/open_explorer", { method: "POST", json: { path: currentDir } });
      toast("Opened in Windows Explorer", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("filesTableBody").addEventListener("click", async (e) => {
    const openDir = e.target.closest("[data-open-dir]");
    if (openDir) {
      loadFiles(openDir.dataset.openDir);
      return;
    }
    const preview = e.target.closest("[data-preview]");
    if (preview) {
      try {
        const res = await api(`/api/files/preview?path=${encodeURIComponent(preview.dataset.preview)}`);
        $("previewTitle").textContent = res.path;
        $("previewContent").textContent = res.is_binary
          ? "[Binary file preview not supported — use Download instead]"
          : res.content + (res.truncated ? "\n\n[Truncated at 256 KB]" : "");
        $("previewModal").classList.remove("hidden");
      } catch (err) {
        toast(err.message, "error");
      }
      return;
    }
    const dl = e.target.closest("[data-download]");
    if (dl) {
      const tokenPart = authToken ? `&token=${encodeURIComponent(authToken)}` : "";
      window.open(`/api/files/download?path=${encodeURIComponent(dl.dataset.download)}${tokenPart}`, "_blank");
      return;
    }
    const ren = e.target.closest("[data-rename]");
    if (ren) {
      const newName = prompt("Rename to:", ren.dataset.oldname);
      if (!newName || newName === ren.dataset.oldname) return;
      try {
        await api("/api/files/rename", { method: "POST", json: { path: ren.dataset.rename, new_name: newName } });
        toast("Renamed", "success");
        loadFiles(currentDir);
      } catch (err) {
        toast(err.message, "error");
      }
      return;
    }
    const del = e.target.closest("[data-delete]");
    if (del) {
      if (!confirm(`Move "${del.dataset.name}" to the Recycle Bin?`)) return;
      try {
        await api("/api/files/delete", { method: "POST", json: { path: del.dataset.delete, recycle: true } });
        toast("Moved to Recycle Bin", "success");
        loadFiles(currentDir);
      } catch (err) {
        toast(err.message, "error");
      }
    }
  });

  $("btnClosePreview").addEventListener("click", () => $("previewModal").classList.add("hidden"));

  // --- Terminal ---
  async function runTerminalCommand() {
    const command = $("termCmdInput").value.trim();
    if (!command) return;
    const shell = $("termShell").value;
    const cwd = $("termCwd").value.trim() || null;
    $("termStatus").textContent = "Running...";
    try {
      const { result } = await api("/api/terminal/run", {
        method: "POST",
        json: { command, shell, cwd },
      });
      $("termStatus").textContent = `Exit ${result.returncode} • ${result.duration_ms} ms • ${result.cwd}`;
      const combined = [result.stdout, result.stderr ? `[stderr]\n${result.stderr}` : ""].filter(Boolean).join("\n");
      $("termOutput").textContent = combined || "(No output)";
      loadHistory();
    } catch (err) {
      $("termStatus").textContent = "Error";
      $("termOutput").textContent = err.message;
      toast(err.message, "error");
    }
  }

  async function loadHistory() {
    try {
      const { history } = await api("/api/terminal/history");
      $("termHistory").innerHTML = history
        .map(
          (h) => `
          <div class="history-item" data-cmd="${escapeHtml(h.command)}" data-shell="${escapeHtml(h.shell)}">
            <span><strong>[${escapeHtml(h.shell)}]</strong> ${escapeHtml(h.command)}</span>
            <span class="muted">exit ${h.returncode} (${h.duration_ms}ms)</span>
          </div>`
        )
        .join("");
    } catch {}
  }

  $("btnRunCmd").addEventListener("click", runTerminalCommand);
  $("termCmdInput").addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key === "Enter") runTerminalCommand();
  });

  document.querySelectorAll(".quick-cmds .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("termCmdInput").value = chip.dataset.cmd;
      runTerminalCommand();
    });
  });

  $("termHistory").addEventListener("click", (e) => {
    const item = e.target.closest("[data-cmd]");
    if (!item) return;
    $("termCmdInput").value = item.dataset.cmd;
    $("termShell").value = item.dataset.shell;
  });

  // --- Global Topbar Controls (Lock, Power, Mobile QR, Token) ---
  $("btnInputLock").addEventListener("click", async () => {
    try {
      const res = await api("/api/input/lock", { method: "POST", json: { locked: !inputLocked } });
      updateLockButton(res.input_locked);
      toast(res.input_locked ? "Remote input locked" : "Remote input unlocked", "info");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnPowerMenu").addEventListener("click", () => $("powerModal").classList.remove("hidden"));
  $("btnClosePower").addEventListener("click", () => $("powerModal").classList.add("hidden"));

  $("powerGrid").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-power]");
    if (!btn) return;
    const action = btn.dataset.power;
    const delay = Number($("powerDelay").value) || 0;
    if (!confirm(`Confirm Windows action: ${action.toUpperCase()}?`)) return;
    try {
      await api("/api/power", { method: "POST", json: { action, delay_seconds: delay } });
      toast(`Power action "${action}" triggered`, "success");
      $("powerModal").classList.add("hidden");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnCancelShutdown").addEventListener("click", async () => {
    try {
      const res = await api("/api/power", { method: "POST", json: { action: "cancel_shutdown" } });
      toast(res.ok ? "Cancelled pending shutdown" : (res.detail || "No shutdown pending"), "info");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnMobileQR").addEventListener("click", async () => {
    try {
      const data = await api("/api/mobile/qr");
      $("qrSvgBox").innerHTML = data.svg;
      $("qrUrlText").textContent = data.url;
      $("qrLanHint").textContent = data.lan_enabled
        ? "LAN mode active — scan with your phone on the same Wi-Fi."
        : "Server is bound to localhost (127.0.0.1). Restart with `python main.py --lan` so your phone can connect over Wi-Fi.";
      $("qrModal").classList.remove("hidden");
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("btnCloseQR").addEventListener("click", () => $("qrModal").classList.add("hidden"));

  $("btnToken").addEventListener("click", () => {
    const next = prompt("Enter session auth token (leave blank to keep current):", authToken);
    if (next !== null) {
      authToken = next.trim();
      sessionStorage.setItem("pc_control_token", authToken);
      refreshOverview();
    }
  });

  // Boot
  refreshOverview();
  setInterval(() => {
    if (currentTab === "overview") refreshOverview();
  }, 2500);
})();
