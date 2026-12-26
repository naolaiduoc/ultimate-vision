/* Ultimate Vision 3.0 — Light Studio Remote Desktop Controller
 * - Clean 9-Digit ID with Automatic 3-Tier Cascade:
 *     1) Direct LAN (<1ms) -> 2) Direct UDP WebRTC P2P (~15-35ms full fiber!) -> 3) Hidden TLS Tunnel fallback
 * - Pixel-Exact Real-Time Host Cursor Sync (3ds Max gizmo/crosshair/orbit & AutoCAD coordinate crosshair!)
 * - Bidirectional File Manager (Client <-> Host browse, mkdir, upload & download)
 * - Persistent Saved Machines / IP History + Custom Personal Password
 * - Zero-race WebCodecs H.264 decoder + Weak-GPU protection + 3ds Max CAD Crisp 4:4:4
 */

(() => {
  "use strict";

  const BIN_H264_FRAME = 0x01;
  const BIN_JPEG_FULL = 0x02;
  const BIN_JPEG_TILE = 0x03;
  const BIN_PING = 0x04;
  const BIN_PONG = 0x05;
  const BIN_FILE_CHUNK = 0x06;
  const BIN_FILE_DOWN_CHUNK = 0x07;
  const BIN_FRAG = 0x08;
  const BIN_MOUSE_MOVE = 0x10;
  const WEBRTC_SAFE_CHUNK = 14800;

  const PRESET_HINTS = {
    cad_crisp: "60 FPS siêu mượt khi xoay viewport + tự làm nét 4:4:4 sắc cạnh wireframe khi dừng chuột.",
    ultra_low_latency: "Độ trễ thấp nhất 60 FPS Full HD, tối ưu băng thông Internet & phản hồi tức thời.",
    low_gpu_client: "Tự giới hạn luồng giải mã nhẹ (1600×900 @ 45 FPS) giúp laptop văn phòng / GPU yếu chạy mượt 3ds Max.",
    tile_safe: "Truyền vùng thay đổi (Dirty-Tile JPEG), không cần giải mã video GPU — tương thích mọi máy tính cũ.",
  };

  // ==================== SHA-256 WITH NON-HTTPS FALLBACK ====================
  async function sha256Hex(str) {
    if (window.crypto && window.crypto.subtle) {
      const buf = new TextEncoder().encode(str);
      const hash = await crypto.subtle.digest("SHA-256", buf);
      return Array.from(new Uint8Array(hash))
        .map((b) => b.toString(16).padStart(2, "0"))
        .join("");
    }
    const utf8 = new TextEncoder().encode(str);
    const words = [];
    for (let i = 0; i < utf8.length; i++) words[i >> 2] |= utf8[i] << (24 - (i % 4) * 8);
    const bitLen = utf8.length * 8;
    words[bitLen >> 5] |= 0x80 << (24 - (bitLen % 32));
    words[(((bitLen + 64) >> 9) << 4) + 15] = bitLen;
    const K = [
      0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
      0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
      0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
      0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
      0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
      0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
      0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
      0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2,
    ];
    let H = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
    const W = new Array(64);
    const rotr = (n, x) => (x >>> n) | (x << (32 - n));
    for (let i = 0; i < words.length; i += 16) {
      let [a, b, c, d, e, f, g, h] = H;
      for (let t = 0; t < 64; t++) {
        if (t < 16) W[t] = words[i + t] | 0;
        else {
          const s0 = rotr(7, W[t - 15]) ^ rotr(18, W[t - 15]) ^ (W[t - 15] >>> 3);
          const s1 = rotr(17, W[t - 2]) ^ rotr(19, W[t - 2]) ^ (W[t - 2] >>> 10);
          W[t] = (W[t - 16] + s0 + W[t - 7] + s1) | 0;
        }
        const T1 = (h + (rotr(6, e) ^ rotr(11, e) ^ rotr(25, e)) + ((e & f) ^ (~e & g)) + K[t] + W[t]) | 0;
        const T2 = ((rotr(2, a) ^ rotr(13, a) ^ rotr(22, a)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + T1) | 0; d = c; c = b; b = a; a = (T1 + T2) | 0;
      }
      H = [(H[0]+a)|0,(H[1]+b)|0,(H[2]+c)|0,(H[3]+d)|0,(H[4]+e)|0,(H[5]+f)|0,(H[6]+g)|0,(H[7]+h)|0];
    }
    return H.map((x) => (x >>> 0).toString(16).padStart(8, "0")).join("");
  }

  // ==================== WEBRTC DATACHANNEL TRANSPORT ADAPTER ====================
  class WebRTCTransportAdapter {
    constructor(pc, dc) {
      this.pc = pc;
      this.dc = dc;
      this.onmessage = null;
      this.onclose = null;
      this.onerror = null;
      this._fragSeq = 0;
      this._pending = new Map();

      dc.binaryType = "arraybuffer";
      dc.onmessage = (ev) => {
        if (ev.data instanceof ArrayBuffer) {
          const assembled = this._feedBinary(ev.data);
          if (assembled && this.onmessage) this.onmessage({ data: assembled });
        } else if (this.onmessage) {
          this.onmessage(ev);
        }
      };
      dc.onclose = () => { if (this.onclose) this.onclose(); };
      dc.onerror = (e) => { if (this.onerror) this.onerror(e); };
      pc.onconnectionstatechange = () => {
        if (["failed", "closed", "disconnected"].includes(pc.connectionState)) {
          if (this.onclose) this.onclose();
        }
      };
    }

    get readyState() {
      return this.dc.readyState === "open" ? WebSocket.OPEN : WebSocket.CLOSED;
    }

    get bufferedAmount() {
      return this.dc.bufferedAmount || 0;
    }

    _feedBinary(buf) {
      if (buf.byteLength < 7) return buf;
      const dv = new DataView(buf);
      if (dv.getUint8(0) !== BIN_FRAG) return buf;
      const mid = dv.getUint16(1, false);
      const idx = dv.getUint16(3, false);
      const total = dv.getUint16(5, false);
      if (total <= 0 || idx >= total) return null;
      let entry = this._pending.get(mid);
      if (!entry || entry.total !== total) {
        if (this._pending.size > 32) this._pending.clear();
        entry = { total, count: 0, chunks: new Array(total), byteLen: 0 };
        this._pending.set(mid, entry);
      }
      if (!entry.chunks[idx]) {
        const part = new Uint8Array(buf, 7);
        entry.chunks[idx] = part;
        entry.count++;
        entry.byteLen += part.byteLength;
      }
      if (entry.count === entry.total) {
        this._pending.delete(mid);
        const merged = new Uint8Array(entry.byteLen);
        let off = 0;
        for (const c of entry.chunks) {
          merged.set(c, off);
          off += c.byteLength;
        }
        return merged.buffer;
      }
      return null;
    }

    send(data) {
      if (this.dc.readyState !== "open") return;
      if (typeof data === "string") {
        this.dc.send(data);
        return;
      }
      const bytes = data instanceof ArrayBuffer ? new Uint8Array(data) : new Uint8Array(data.buffer || data);
      if (bytes.byteLength <= WEBRTC_SAFE_CHUNK) {
        this.dc.send(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength));
        return;
      }
      const total = Math.ceil(bytes.byteLength / WEBRTC_SAFE_CHUNK);
      const mid = (++this._fragSeq) & 0xffff;
      for (let i = 0; i < total; i++) {
        const slice = bytes.subarray(i * WEBRTC_SAFE_CHUNK, (i + 1) * WEBRTC_SAFE_CHUNK);
        const pkt = new Uint8Array(7 + slice.byteLength);
        const dv = new DataView(pkt.buffer);
        dv.setUint8(0, BIN_FRAG);
        dv.setUint16(1, mid, false);
        dv.setUint16(3, i, false);
        dv.setUint16(5, total, false);
        pkt.set(slice, 7);
        this.dc.send(pkt.buffer);
      }
    }

    close() {
      try { this.dc.close(); } catch (_) {}
      try { this.pc.close(); } catch (_) {}
    }
  }

  async function dialWebRTCP2P(deviceIdDigits, connectTimeoutMs = 6500) {
    if (typeof RTCPeerConnection !== "function") {
      throw new Error("Trình duyệt không hỗ trợ WebRTC P2P");
    }
    const pc = new RTCPeerConnection({
      iceServers: [
        { urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] },
        { urls: ["stun:stun.cloudflare.com:3478"] },
      ],
    });
    const dc = pc.createDataChannel("uv", { ordered: true });
    // Embed 9-digit deviceId prefix so per-device Cloudflare Durable Object routes answer cleanly!
    const callId = `${deviceIdDigits}_${Math.random().toString(36).slice(2, 10)}`;

    let resolveOpen, rejectOpen;
    let connectTimer = null;
    const openPromise = new Promise((resolve, reject) => {
      resolveOpen = resolve;
      rejectOpen = reject;
      dc.onopen = () => {
        if (connectTimer) clearTimeout(connectTimer);
        resolve(new WebRTCTransportAdapter(pc, dc));
      };
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed") {
          if (connectTimer) clearTimeout(connectTimer);
          try { pc.close(); } catch (_) {}
          reject(new Error("WebRTC ICE failed"));
        }
      };
    });

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);

    // Gather STUN ICE candidates (cap at 2.0s for fast snappy startup!)
    if (pc.iceGatheringState !== "complete") {
      await new Promise((resolve) => {
        const t = setTimeout(resolve, 2000);
        pc.onicegatheringstatechange = () => {
          if (pc.iceGatheringState === "complete") { clearTimeout(t); resolve(); }
        };
      });
    }

    const offerRes = await fetch(`/api/dir/offer/${deviceIdDigits}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ call_id: callId, sdp: pc.localDescription.sdp, type: pc.localDescription.type }),
    });
    if (!offerRes.ok) {
      pc.close();
      throw new Error("Không gửi được tín hiệu P2P tới ID này");
    }

    // Poll for Host SDP Answer (up to 6.5s)
    const deadline = performance.now() + 6500;
    let answered = false;
    while (performance.now() < deadline) {
      const r = await fetch(`/api/dir/answer/${callId}`);
      const d = await r.json();
      if (d.ready && d.sdp) {
        await pc.setRemoteDescription({ type: d.type || "answer", sdp: d.sdp });
        answered = true;
        break;
      }
      await new Promise((res) => setTimeout(res, 220));
    }
    if (!answered) {
      pc.close();
      throw new Error("Máy đích không phản hồi tín hiệu WebRTC");
    }

    // Start ICE+DTLS connect timer AFTER SDP answer is applied
    if (dc.readyState === "open") {
      return new WebRTCTransportAdapter(pc, dc);
    }
    connectTimer = setTimeout(() => {
      try { pc.close(); } catch (_) {}
      rejectOpen(new Error("WebRTC P2P timeout"));
    }, connectTimeoutMs);
    return await openPromise;
  }

  function detectClientGpu() {
    let renderer = "Unknown GPU";
    let tier = "medium";
    try {
      const c = document.createElement("canvas");
      const gl = c.getContext("webgl") || c.getContext("experimental-webgl");
      if (gl) {
        const ext = gl.getExtension("WEBGL_debug_renderer_info");
        renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
      }
    } catch (_) {}
    const low = renderer.toLowerCase();
    if (/rtx|gtx 1[06]|gtx 20|rx [567]\d{2}|radeon pro|arc a\d|apple m[1234]/.test(low)) tier = "high";
    else if (/swiftshader|llvmpipe|microsoft basic|intel.*hd graphics|uhd graphics 6|vega 3|software/.test(low)) tier = "low";
    return { renderer, tier, webcodecsH264: typeof window.VideoDecoder === "function", hwDecodeSupported: true, swDecodeSupported: true };
  }

  async function probeWebCodecsCapabilities(gpuInfo) {
    if (!gpuInfo.webcodecsH264) {
      gpuInfo.hwDecodeSupported = false;
      gpuInfo.swDecodeSupported = false;
      return;
    }
    try {
      const hw = await VideoDecoder.isConfigSupported({ codec: "avc1.4d4028", codedWidth: 1920, codedHeight: 1080, optimizeForLatency: true, hardwareAcceleration: "prefer-hardware" });
      gpuInfo.hwDecodeSupported = !!hw.supported;
    } catch (_) { gpuInfo.hwDecodeSupported = false; }
    try {
      const sw = await VideoDecoder.isConfigSupported({ codec: "avc1.4d4028", codedWidth: 1920, codedHeight: 1080, optimizeForLatency: true, hardwareAcceleration: "prefer-software" });
      gpuInfo.swDecodeSupported = !!sw.supported;
    } catch (_) { gpuInfo.swDecodeSupported = true; }
  }

  function extractAvcCodecFromAnnexB(bytes) {
    const n = bytes.length;
    for (let i = 0; i < n - 6; i++) {
      if (bytes[i] === 0 && bytes[i + 1] === 0) {
        let nalStart = -1;
        if (bytes[i + 2] === 1) nalStart = i + 3;
        else if (bytes[i + 2] === 0 && bytes[i + 3] === 1) nalStart = i + 4;
        if (nalStart > 0 && nalStart + 3 < n) {
          if ((bytes[nalStart] & 0x1f) === 7) {
            const p = bytes[nalStart + 1].toString(16).padStart(2, "0");
            const c = bytes[nalStart + 2].toString(16).padStart(2, "0");
            const l = bytes[nalStart + 3].toString(16).padStart(2, "0");
            return `avc1.${p}${c}${l}`;
          }
          i = nalStart;
        }
      }
    }
    return null;
  }

  function formatBytes(n) {
    if (!n || n < 0) return "";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  // ==================== APP STATE ====================
  const state = {
    localState: null,
    clientGpu: detectClientGpu(),
    connectMode: "internet",
    ws: null,
    transportLabel: "LAN",
    connected: false,
    decoder: null,
    decoderConfigKey: "",
    decoderWaitingKey: true,
    decoderAccel: "prefer-hardware",
    decoderModeLabel: "INIT",
    droppedForLag: 0,
    totalDecodedFrames: 0,
    lastCursorHash: "",
    pingTimer: null,
    rttMs: 0,
    renderedFrames: 0,
    lastFpsTs: performance.now(),
    lastTileFrameTs: 0,
    pointerLocked: false,
    pendingMouseMove: null,
    mouseRaf: null,
    fsCurrentPath: "",
    fsParentPath: "",
    activeDownloads: {},
    personalPwdInitialized: false,
  };

  const $ = (id) => document.getElementById(id);
  const canvas = $("remoteCanvas");
  const ctx = canvas.getContext("2d", { alpha: false, desynchronized: true });

  function showToast(msg, inViewer = false) {
    const el = inViewer ? $("viewerToast") : $("globalToast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 3000);
  }

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      showToast(`Đã sao chép ${label}`);
    } catch (_) {
      showToast(`${label}: ${text}`);
    }
  }

  // ==================== REAL-TIME HOST CURSOR SHAPE (3DS MAX / AUTOCAD) ====================
  function applyRemoteCursor(msg) {
    if (!msg.visible) {
      canvas.style.cursor = "none";
      state.lastCursorHash = "hidden";
      return;
    }
    if (msg.png && msg.hash !== state.lastCursorHash) {
      state.lastCursorHash = msg.hash || "";
      const hx = Math.max(0, Number(msg.hx || 0));
      const hy = Math.max(0, Number(msg.hy || 0));
      canvas.style.cursor = `url("${msg.png}") ${hx} ${hy}, auto`;
    }
  }

  // ==================== DASHBOARD API ====================
  async function refreshDashboard() {
    try {
      const res = await fetch("/api/state");
      const st = await res.json();
      state.localState = st;

      $("myDeviceId").textContent = st.formatted_id;
      $("myPassword").textContent = st.password;
      const primaryLan = (st.lan_ips && st.lan_ips[0]) ? `${st.lan_ips[0]}:${st.host_port}` : `127.0.0.1:${st.host_port}`;
      $("myLanAddress").textContent = primaryLan;
      $("chkAllowControl").checked = !!st.allow_control;
      $("chkInternetTunnel").checked = !!st.internet_tunnel_enabled;

      if (!state.personalPwdInitialized && document.activeElement !== $("inputPersonalPwd")) {
        $("inputPersonalPwd").value = st.personal_password || "";
        state.personalPwdInitialized = true;
      }
      const pBadge = $("personalPwdBadge");
      pBadge.textContent = st.has_personal_password ? "Đang kích hoạt" : "Chưa đặt";
      pBadge.className = st.has_personal_password ? "chip chip-ok" : "chip chip-muted";

      // Directory & Internet status
      const dirUrl = st.directory_url || "";
      const isCloudDir = dirUrl.startsWith("https://") || (dirUrl.startsWith("http://") && !dirUrl.includes("127.0.0.1") && !dirUrl.includes("localhost"));
      $("myDirStatus").textContent = isCloudDir ? dirUrl.replace(/^https?:\/\//, "") : "Local (Chưa gắn Cloudflare)";
      $("myDirStatus").title = dirUrl;

      const tun = st.internet_tunnel || {};
      const pill = $("internetPill");
      const pillTxt = $("internetPillText");
      const codeEl = $("myInternetCode");
      const subEl = $("internetSubStatus");
      const p2pBadge = $("p2pReadyBadge");
      pill.classList.remove("online", "offline", "pending");

      if (st.directory_connected && isCloudDir) {
        pill.classList.add("online");
        pillTxt.textContent = "Sẵn sàng ID 9 số (WebRTC P2P Internet)";
        subEl.textContent = "Đưa đúng 9 chữ số & mật khẩu — tự động nối WebRTC P2P siêu mượt (~15-35ms)";
        p2pBadge.textContent = "P2P Online";
        p2pBadge.className = "chip chip-ok";
      } else if (tun.status === "online" && tun.internet_code) {
        pill.classList.add("online");
        pillTxt.textContent = "Sẵn sàng Internet + WebRTC LAN";
        subEl.textContent = "Đã bật P2P cục bộ. Dán Cloudflare Workers URL trong Cài đặt để dùng 9 số xuyên Internet";
        p2pBadge.textContent = "P2P Local";
        p2pBadge.className = "chip chip-info";
      } else if (st.directory_connected) {
        pill.classList.add("online");
        pillTxt.textContent = "WebRTC P2P cục bộ sẵn sàng";
        subEl.textContent = "Đã sẵn sàng 9 số trong mạng LAN (vào Cài đặt gắn Cloudflare để dùng xuyên Internet)";
        p2pBadge.textContent = "P2P Local";
        p2pBadge.className = "chip chip-info";
      } else {
        pill.classList.add("pending");
        pillTxt.textContent = "Đang khởi tạo mạng...";
        subEl.textContent = "Đang kết nối trạm danh bạ & WebRTC P2P...";
      }

      if (tun.status === "online" && tun.internet_code) {
        codeEl.textContent = tun.internet_code;
        codeEl.title = tun.internet_code;
      } else if (!st.internet_tunnel_enabled) {
        codeEl.textContent = "Đang tắt";
      } else {
        codeEl.textContent = tun.error || "Đang tạo đường hầm dự phòng...";
      }

      const box = $("activeSessionsBox");
      const list = $("activeSessionsList");
      if (st.active_sessions && st.active_sessions.length > 0) {
        box.classList.remove("hidden");
        list.innerHTML = st.active_sessions.map((s) => `<div>• ${escapeHtml(s.peer)} (${escapeHtml(s.preset)})</div>`).join("");
      } else {
        box.classList.add("hidden");
      }

      renderSavedConnections(st.saved_connections || []);
    } catch (err) {
      console.error("refreshDashboard failed", err);
    }
  }

  async function loadSystemReport() {
    try {
      const res = await fetch("/api/system");
      const rep = await res.json();
      $("hostEncoderBadge").textContent = `Encoder: ${rep.recommended_encoder}`;
      $("gpuList").innerHTML = (rep.gpus || [])
        .map(
          (g) =>
            `<div class="gpu-item"><span><b>${escapeHtml(g.vendor)}</b> — ${escapeHtml(g.name)}</span><span class="mono muted">${
              g.vram_mb ? Math.round(g.vram_mb / 1024) + " GB VRAM" : "Shared"
            }</span></div>`
        )
        .join("");
      $("gpuAdvice").innerHTML = (rep.advice || []).map((a) => `<div>• ${escapeHtml(a)}</div>`).join("");
    } catch (_) {}
  }

  function renderSavedConnections(items) {
    const list = $("savedList");
    if (!items.length) {
      list.innerHTML = `<div class="saved-empty">Chưa có máy nào được lưu. Mỗi khi kết nối thành công hoặc bấm <b>Lưu máy</b>, ID / IP sẽ tự động lưu tại đây.</div>`;
      return;
    }

    const svgGlobe = `<svg class="ic-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>`;
    const svgZap = `<svg class="ic-sm" viewBox="0 0 24 24"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`;
    const svgPin = `<svg class="ic-sm" viewBox="0 0 24 24"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16h14v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>`;
    const svgTrash = `<svg class="ic-sm" viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/></svg>`;

    list.innerHTML = items
      .map(
        (it) => `
      <div class="saved-item ${it.pinned ? "pinned" : ""}" data-conn-id="${escapeHtml(it.id)}">
        <div class="saved-left">
          <div class="saved-icon">${it.mode === "lan" ? svgZap : svgGlobe}</div>
          <div class="saved-info">
            <div class="saved-name">${escapeHtml(it.label || it.target)}</div>
            <div class="saved-target mono">${it.mode === "lan" ? "LAN" : "ID/P2P"} • ${escapeHtml(it.target)}</div>
          </div>
        </div>
        <div class="saved-actions">
          <button type="button" class="btn-icon-xs btn-pin ${it.pinned ? "active" : ""}" data-pin="${escapeHtml(it.id)}" title="Ghim lên đầu">${svgPin}</button>
          <button type="button" class="btn-icon-xs btn-del" data-del="${escapeHtml(it.id)}" title="Xóa khỏi danh bạ">${svgTrash}</button>
        </div>
      </div>`
      )
      .join("");

    list.querySelectorAll(".saved-item").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-pin]") || e.target.closest("[data-del]")) return;
        const item = items.find((x) => x.id === el.dataset.connId);
        if (!item) return;
        setConnectMode(item.mode === "lan" ? "lan" : "internet");
        if (item.mode === "lan") $("inputLanTarget").value = item.target;
        else $("inputInternetTarget").value = item.target;
        $("inputSaveAlias").value = item.label || "";
        $("inputPartnerPwd").focus();
      });
    });

    list.querySelectorAll("[data-pin]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await fetch("/api/connections/pin", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: btn.dataset.pin }) });
        refreshDashboard();
      });
    });

    list.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await fetch("/api/connections/delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: btn.dataset.del }) });
        refreshDashboard();
      });
    });
  }

  function setConnectMode(mode) {
    state.connectMode = mode;
    $("tabInternet").classList.toggle("active", mode === "internet");
    $("tabLan").classList.toggle("active", mode === "lan");
    $("fieldInternetTarget").classList.toggle("hidden", mode !== "internet");
    $("fieldLanHost").classList.toggle("hidden", mode !== "lan");
    $("connectError").classList.add("hidden");
  }

  // ==================== WEBCODECS DECODER ====================
  function destroyDecoder() {
    if (state.decoder) { try { state.decoder.close(); } catch (_) {} state.decoder = null; }
    state.decoderConfigKey = "";
    state.decoderWaitingKey = true;
    state.droppedForLag = 0;
  }

  function chooseAcceleration() {
    const pref = $("selectDecodeMode").value;
    if (pref === "prefer-software") return "prefer-software";
    if (pref === "prefer-hardware") return state.clientGpu.hwDecodeSupported ? "prefer-hardware" : "prefer-software";
    return (state.clientGpu.tier === "low" || !state.clientGpu.hwDecodeSupported) ? "prefer-software" : "prefer-hardware";
  }

  function ensureDecoderSync(codecStr, width, height) {
    if (typeof window.VideoDecoder !== "function") return false;
    const accel = chooseAcceleration();
    const key = `${codecStr}|${width}x${height}|${accel}`;
    if (state.decoder && state.decoderConfigKey === key && state.decoder.state === "configured") return true;

    destroyDecoder();
    state.decoderAccel = accel;
    state.decoderModeLabel = accel === "prefer-hardware" ? "H264-HW" : "H264-SW";
    $("mDec").textContent = state.decoderModeLabel;

    state.decoder = new VideoDecoder({
      output: (frame) => {
        if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
          canvas.width = frame.displayWidth;
          canvas.height = frame.displayHeight;
        }
        ctx.drawImage(frame, 0, 0, canvas.width, canvas.height);
        frame.close();
        $("stillBadge").classList.add("hidden");
        state.renderedFrames++;
        state.totalDecodedFrames++;
      },
      error: () => {
        destroyDecoder();
        if ($("selectDecodeMode").value !== "prefer-software") {
          $("selectDecodeMode").value = "prefer-software";
          state.clientGpu.hwDecodeSupported = false;
          showToast("GPU Client báo lỗi giải mã phần cứng — đã tự chuyển giải mã CPU an toàn", true);
        }
        sendJson({ type: "request_keyframe" });
      },
    });

    try {
      state.decoder.configure({ codec: codecStr, codedWidth: width, codedHeight: height, optimizeForLatency: true, hardwareAcceleration: accel });
      state.decoderConfigKey = key;
      state.decoderWaitingKey = true;
      return true;
    } catch (_) {
      destroyDecoder();
      return false;
    }
  }

  function handleH264Packet(view, buf) {
    const flags = view.getUint8(1);
    const isKey = (flags & 0x01) !== 0;
    const width = view.getUint16(6, false);
    const height = view.getUint16(8, false);
    const tsMs = view.getFloat64(10, false);
    const payload = new Uint8Array(buf, 18);

    if (isKey) {
      const codec = extractAvcCodecFromAnnexB(payload) || "avc1.4d4028";
      if (!ensureDecoderSync(codec, width, height)) {
        sendJson({ type: "set_stream_config", preset: "tile_safe" });
        return;
      }
      state.decoderWaitingKey = false;
    }
    if (!state.decoder || state.decoder.state !== "configured" || state.decoderWaitingKey) return;

    if (!isKey && state.decoder.decodeQueueSize > 2) {
      state.droppedForLag++;
      if (state.droppedForLag >= 18) {
        state.droppedForLag = 0;
        if (state.decoderAccel === "prefer-hardware" && $("selectDecodeMode").value === "auto") {
          $("selectDecodeMode").value = "prefer-software";
          showToast("Phát hiện GPU Client quá tải — đã tự chuyển chế độ giải mã nhẹ", true);
        }
        sendJson({ type: "request_keyframe" });
      }
      return;
    }

    try {
      state.decoder.decode(new EncodedVideoChunk({ type: isKey ? "key" : "delta", timestamp: Math.round(tsMs * 1000), data: payload }));
    } catch (_) {
      state.decoderWaitingKey = true;
      sendJson({ type: "request_keyframe" });
    }
  }

  async function handleJpegFull(view, buf) {
    const isStill = (view.getUint8(1) & 0x01) !== 0;
    const width = view.getUint16(6, false);
    const height = view.getUint16(8, false);
    const payload = new Uint8Array(buf, 18);
    try {
      const bmp = await createImageBitmap(new Blob([payload], { type: "image/jpeg" }));
      if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
      ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
      bmp.close();
      state.renderedFrames++;
      state.totalDecodedFrames++;
      $("stillBadge").classList.toggle("hidden", !isStill);
      if (!isStill) $("mDec").textContent = "TILE-2D";
    } catch (_) {}
  }

  async function handleJpegTile(view, buf) {
    const fw = view.getUint16(6, false);
    const fh = view.getUint16(8, false);
    const x = view.getUint16(10, false);
    const y = view.getUint16(12, false);
    const w = view.getUint16(14, false);
    const h = view.getUint16(16, false);
    const tsMs = view.getFloat64(18, false);
    const payload = new Uint8Array(buf, 26);
    try {
      const bmp = await createImageBitmap(new Blob([payload], { type: "image/jpeg" }));
      if (canvas.width !== fw || canvas.height !== fh) { canvas.width = fw; canvas.height = fh; }
      ctx.drawImage(bmp, x, y, w, h);
      bmp.close();
      $("mDec").textContent = "TILE-2D";
      if (Math.abs(tsMs - state.lastTileFrameTs) > 2.0) {
        state.lastTileFrameTs = tsMs;
        state.renderedFrames++;
        state.totalDecodedFrames++;
      }
    } catch (_) {}
  }

  // ==================== 2-WAY FILE TRANSFER ====================
  function setFsProgress(visible, label = "", pct = 0) {
    $("fsProgressWrap").classList.toggle("hidden", !visible);
    if (visible) {
      $("fsProgressLabel").textContent = label;
      $("fsProgressPct").textContent = `${pct}%`;
      $("fsProgressFill").style.width = `${pct}%`;
    }
  }

  function requestRemoteDir(path) {
    $("fsList").innerHTML = `<div class="fs-empty">Đang tải danh sách...</div>`;
    sendJson({ type: "fs_list", path: path || "" });
  }

  function renderRemoteDir(msg) {
    state.fsCurrentPath = msg.path || "";
    state.fsParentPath = msg.parent || "";
    $("fsPathText").textContent = msg.path || "Máy đối tác (Ổ đĩa & Thư mục nhanh)";
    $("fsPathText").title = msg.path || "";

    if (msg.error) { $("fsList").innerHTML = `<div class="fs-empty">${escapeHtml(msg.error)}</div>`; return; }
    const items = msg.items || [];
    if (!items.length) { $("fsList").innerHTML = `<div class="fs-empty">Thư mục trống</div>`; return; }

    const svgDrive = `<svg class="ic fs-icon-drive" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="16" rx="2"/><line x1="6" y1="16" x2="6.01" y2="16"/><line x1="10" y1="16" x2="10.01" y2="16"/></svg>`;
    const svgFolder = `<svg class="ic fs-icon-dir" viewBox="0 0 24 24"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
    const svgFile = `<svg class="ic fs-icon-file" viewBox="0 0 24 24"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="13 2 13 9 20 9"/></svg>`;
    const svgDown = `<svg class="ic-sm" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`;

    $("fsList").innerHTML = items
      .map((it, idx) => {
        const icon = it.kind === "drive" ? svgDrive : it.is_dir ? svgFolder : svgFile;
        const right = it.is_dir
          ? `<span class="fs-size">Mở</span>`
          : `<div style="display:flex;align-items:center;gap:6px"><span class="fs-size">${formatBytes(it.size)}</span><button class="btn-icon-xs" data-dl-idx="${idx}" title="Tải về máy này">${svgDown}</button></div>`;
        return `<div class="fs-item" data-fs-idx="${idx}"><div class="fs-item-left">${icon}<span class="fs-name" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</span></div>${right}</div>`;
      })
      .join("");

    $("fsList").querySelectorAll("[data-fs-idx]").forEach((el) => {
      el.addEventListener("click", (e) => {
        const dlBtn = e.target.closest("[data-dl-idx]");
        const item = items[Number(el.dataset.fsIdx)];
        if (!item) return;
        if (dlBtn) { e.stopPropagation(); startDownloadFromHost(item); }
        else if (item.is_dir) requestRemoteDir(item.path);
      });
    });
  }

  function startDownloadFromHost(item) {
    const fid = Math.random().toString(36).slice(2, 10).padEnd(8, "0");
    setFsProgress(true, `Đang tải về: ${item.name}`, 0);
    sendJson({ type: "fs_download", path: item.path, file_id: fid });
  }

  async function handleDownloadStart(msg) {
    const fid = msg.file_id;
    const res = await fetch("/api/local-save/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_id: fid, name: msg.name }),
    });
    const saved = await res.json();
    state.activeDownloads[fid] = { name: msg.name, size: msg.size || 0, received: 0, path: saved.path, chain: Promise.resolve() };
    setFsProgress(true, `Tải về: ${msg.name}`, 0);
  }

  function handleDownloadBinaryChunk(buf) {
    const fid = new TextDecoder().decode(new Uint8Array(buf, 1, 8));
    const payload = new Uint8Array(buf, 9);
    const dl = state.activeDownloads[fid];
    if (!dl) return;
    dl.received += payload.byteLength;
    const pct = dl.size > 0 ? Math.min(100, Math.round((dl.received / dl.size) * 100)) : 50;
    setFsProgress(true, `Tải về: ${dl.name}`, pct);
    const copy = payload.slice().buffer;
    dl.chain = dl.chain.then(() => fetch(`/api/local-save/chunk/${encodeURIComponent(fid)}`, { method: "POST", body: copy }));
  }

  async function handleDownloadEnd(msg) {
    const dl = state.activeDownloads[msg.file_id];
    if (!dl) return;
    await dl.chain;
    delete state.activeDownloads[msg.file_id];
    const r = await fetch("/api/local-save/end", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file_id: msg.file_id }) });
    const done = await r.json();
    setFsProgress(false);
    showToast(`Đã tải xong → ${done.path}`, true);
  }

  async function sendFiles(fileList) {
    if (!state.connected || !fileList || !fileList.length) return;
    const enc = new TextEncoder();
    for (const file of fileList) {
      const fileId = Math.random().toString(36).slice(2, 10).padEnd(8, "0");
      const fidBytes = enc.encode(fileId).subarray(0, 8);
      setFsProgress(true, `Đang gửi: ${file.name}`, 0);
      sendJson({ type: "file_start", file_id: fileId, name: file.name, size: file.size, dest_dir: state.fsCurrentPath || "" });

      const chunkSize = 128 * 1024;
      let offset = 0;
      while (offset < file.size && state.ws && state.ws.readyState === WebSocket.OPEN) {
        const slice = await file.slice(offset, offset + chunkSize).arrayBuffer();
        const packet = new Uint8Array(9 + slice.byteLength);
        packet[0] = BIN_FILE_CHUNK;
        packet.set(fidBytes, 1);
        packet.set(new Uint8Array(slice), 9);
        state.ws.send(packet.buffer);
        offset += slice.byteLength;
        setFsProgress(true, `Đang gửi: ${file.name}`, Math.min(100, Math.round((offset / Math.max(1, file.size)) * 100)));
        while (state.ws && state.ws.bufferedAmount > 2 * 1024 * 1024) {
          await new Promise((r) => setTimeout(r, 10));
        }
      }
      sendJson({ type: "file_end", file_id: fileId });
    }
    setTimeout(() => setFsProgress(false), 600);
  }

  // ==================== SMART 3-TIER SESSION CONNECTION ====================
  function sendJson(obj) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      state.ws.send(JSON.stringify(obj));
    }
  }

  function showConnectError(msg) {
    const el = $("connectError");
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function setConnectingUI(busy, label = "Đang thiết lập kết nối...") {
    $("btnConnect").disabled = busy;
    $("btnConnectLabel").textContent = busy ? label : "Kết nối điều khiển ngay";
  }

  function openWebSocketPromise(url, timeoutMs = 6000) {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";
      const t = setTimeout(() => { try { ws.close(); } catch (_) {} reject(new Error("WS timeout")); }, timeoutMs);
      ws.onopen = () => { clearTimeout(t); resolve(ws); };
      ws.onerror = () => { clearTimeout(t); reject(new Error("WS error")); };
    });
  }

  function bindSessionTransport(transport, password, preset, savedTarget, savedMode, alias, transportLabel) {
    state.ws = transport;
    state.transportLabel = transportLabel;

    transport.onmessage = async (ev) => {
      if (ev.data instanceof ArrayBuffer) {
        const view = new DataView(ev.data);
        const btype = view.getUint8(0);
        if (btype === BIN_H264_FRAME) handleH264Packet(view, ev.data);
        else if (btype === BIN_JPEG_FULL) await handleJpegFull(view, ev.data);
        else if (btype === BIN_JPEG_TILE) await handleJpegTile(view, ev.data);
        else if (btype === BIN_FILE_DOWN_CHUNK) handleDownloadBinaryChunk(ev.data);
        else if (btype === BIN_PONG && ev.data.byteLength >= 9) {
          state.rttMs = Math.max(0.1, performance.now() - view.getFloat64(1, false));
          $("mRtt").textContent = state.rttMs.toFixed(1);
        }
        return;
      }

      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }

      if (msg.type === "relay_error" || msg.type === "auth_error") {
        setConnectingUI(false);
        showConnectError(msg.message || "Kết nối hoặc mật khẩu không hợp lệ.");
        transport.close();
      } else if (msg.type === "auth_challenge") {
        const [digestCi, digestExact] = await Promise.all([
          sha256Hex(`${msg.nonce}:${password.toUpperCase()}`),
          sha256Hex(`${msg.nonce}:${password}`),
        ]);
        transport.send(JSON.stringify({
          type: "auth_response",
          digest: digestCi,
          digest_exact: digestExact,
          capabilities: {
            webcodecs_h264: state.clientGpu.webcodecsH264,
            gpu_tier: state.clientGpu.tier,
            gpu_renderer: state.clientGpu.renderer,
            preset,
          },
        }));
      } else if (msg.type === "auth_ok") {
        setConnectingUI(false);
        state.connected = true;
        enterViewer(msg, savedTarget, transportLabel);
        fetch("/api/connections", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target: savedTarget, mode: savedMode, label: alias || msg.device_name || savedTarget }),
        }).catch(() => {});
      } else if (msg.type === "cursor_shape") {
        applyRemoteCursor(msg);
      } else if (msg.type === "telemetry") {
        const now = performance.now();
        const dt = (now - state.lastFpsTs) / 1000;
        if (dt >= 0.5) {
          $("mFps").textContent = `${(state.renderedFrames / dt).toFixed(0)}/${Math.round(msg.fps)}`;
          state.renderedFrames = 0;
          state.lastFpsTs = now;
        }
        $("mBw").textContent = (msg.kbps / 1000).toFixed(1);
        $("mEnc").textContent = msg.encoder;
        $("mRes").textContent = msg.resolution || "--";
      } else if (msg.type === "monitor_changed") {
        showToast(`Đã chuyển sang ${msg.monitor?.name || "màn hình mới"}`, true);
      } else if (msg.type === "stream_config_ack") {
        destroyDecoder();
        state.renderedFrames = 0;
        state.lastFpsTs = performance.now();
        showToast(`Chế độ: ${msg.preset}`, true);
      } else if (msg.type === "clipboard" && msg.text) {
        navigator.clipboard?.writeText(msg.text).catch(() => {});
      } else if (msg.type === "file_saved") {
        showToast(`Đã chép sang máy đối tác → ${msg.path}`, true);
        if (!$("fileDrawer").classList.contains("hidden")) requestRemoteDir(state.fsCurrentPath);
      } else if (msg.type === "fs_list_result") {
        renderRemoteDir(msg);
      } else if (msg.type === "fs_error" || msg.type === "file_down_error") {
        setFsProgress(false);
        showToast(msg.message || "Lỗi truy cập file", true);
      } else if (msg.type === "file_down_start") {
        await handleDownloadStart(msg);
      } else if (msg.type === "file_down_end") {
        await handleDownloadEnd(msg);
      }
    };

    transport.onerror = () => {
      if (!state.connected) {
        setConnectingUI(false);
        showConnectError("Mất kết nối tới máy đối tác.");
      }
    };

    transport.onclose = () => {
      const wasConnected = state.connected;
      cleanupViewer();
      if (wasConnected) showToast("Phiên điều khiển đã kết thúc.");
    };
  }

  async function connectRemote(e) {
    e.preventDefault();
    $("connectError").classList.add("hidden");

    const password = $("inputPartnerPwd").value.trim();
    const preset = $("selectPreset").value;
    const rawTarget = (state.connectMode === "lan" ? $("inputLanTarget").value : $("inputInternetTarget").value).trim();
    const alias = $("inputSaveAlias").value.trim();

    if (!password) { showConnectError("Vui lòng nhập mật khẩu của máy đối tác."); return; }
    if (!rawTarget) { showConnectError("Vui lòng nhập ID 9 chữ số hoặc địa chỉ IP máy đối tác."); return; }

    destroyDecoder();
    state.totalDecodedFrames = 0;

    // MODE 1: DIRECT LAN / IP
    if (state.connectMode === "lan") {
      const hostPort = rawTarget.includes(":") ? rawTarget : `${rawTarget}:19777`;
      setConnectingUI(true, "Đang kết nối LAN trực tiếp...");
      try {
        const ws = await openWebSocketPromise(`ws://${hostPort}/ws`, 5000);
        bindSessionTransport(ws, password, preset, hostPort, "lan", alias, "LAN");
      } catch (_) {
        setConnectingUI(false);
        showConnectError("Không kết nối được địa chỉ LAN này. Kiểm tra IP/Port và tường lửa.");
      }
      return;
    }

    // MODE 2: CLEAN 9-DIGIT ID -> SMART 3-TIER CASCADE (1. WebRTC P2P Direct -> 2. Hidden TLS Tunnel Fallback)
    const digitsOnly = rawTarget.replace(/\s+/g, "");
    if (/^\d{9}$/.test(digitsOnly)) {
      const fmtId = `${digitsOnly.slice(0, 3)} ${digitsOnly.slice(3, 6)} ${digitsOnly.slice(6)}`;
      setConnectingUI(true, `Đang tìm ID ${fmtId}...`);
      let lookup;
      try {
        const r = await fetch(`/api/dir/lookup/${digitsOnly}`);
        lookup = await r.json();
        if (!r.ok || !lookup.online) {
          setConnectingUI(false);
          showConnectError(lookup.message || `ID ${fmtId} hiện không trực tuyến trên Trạm danh bạ. Kiểm tra Trạm danh bạ (Cloudflare) trong mục Cài đặt trên cả 2 máy.`);
          return;
        }
      } catch (_) {
        setConnectingUI(false);
        showConnectError("Không thể liên hệ Trạm danh bạ 9 số. Kiểm tra cấu hình trong mục Cài đặt.");
        return;
      }

      // Try Direct UDP WebRTC P2P first (15-35ms full fiber speed!)
      setConnectingUI(true, "Đang mở kết nối WebRTC P2P trực tiếp...");
      try {
        const rtcTransport = await dialWebRTCP2P(digitsOnly, 7000);
        bindSessionTransport(rtcTransport, password, preset, fmtId, "internet", alias || lookup.name, "WebRTC P2P");
        return;
      } catch (p2pErr) {
        console.warn("WebRTC P2P unavailable, trying fallback:", p2pErr);
      }

      // Automatic silent fallback to hidden TLS tunnel if corporate firewall blocked UDP P2P!
      if (lookup.tunnel_wss) {
        setConnectingUI(true, "Đang chuyển qua đường hầm TLS dự phòng...");
        try {
          const proxyUrl = `ws://${location.host}/ws-proxy?target=${encodeURIComponent(lookup.tunnel_wss)}`;
          const ws = await openWebSocketPromise(proxyUrl, 8000);
          bindSessionTransport(ws, password, preset, fmtId, "internet", alias || lookup.name, "TLS Fallback");
          return;
        } catch (_) {}
      }

      setConnectingUI(false);
      showConnectError("Không thiết lập được P2P lẫn đường hầm dự phòng tới ID này. Hãy kiểm tra mạng của máy đích.");
      return;
    }

    // MODE 3: Direct fallback Internet code (e.g. xxx.run.pinggy-free.link or wss://...)
    let wsUrl = rawTarget;
    if (/^https?:\/\//i.test(wsUrl)) wsUrl = wsUrl.replace(/^http/i, "ws").replace(/\/+$/, "") + (wsUrl.endsWith("/ws") ? "" : "/ws");
    else if (/^wss?:\/\//i.test(wsUrl)) wsUrl = wsUrl.replace(/\/+$/, "") + (wsUrl.endsWith("/ws") ? "" : "/ws");
    else wsUrl = `wss://${rawTarget.includes(".") ? rawTarget : rawTarget + ".trycloudflare.com"}/ws`;

    setConnectingUI(true, "Đang kết nối đường hầm TLS...");
    try {
      const connectUrl = wsUrl.startsWith("wss://") ? `ws://${location.host}/ws-proxy?target=${encodeURIComponent(wsUrl)}` : wsUrl;
      const ws = await openWebSocketPromise(connectUrl, 9000);
      bindSessionTransport(ws, password, preset, rawTarget, "internet", alias, "TLS Tunnel");
    } catch (_) {
      setConnectingUI(false);
      showConnectError("Không thể kết nối tới mã đường hầm này. Kiểm tra lại mã hoặc mạng máy đích.");
    }
  }

  function enterViewer(authOk, targetLabel, transportLabel) {
    $("dashboardView").classList.add("hidden");
    $("viewerView").classList.remove("hidden");
    $("fileDrawer").classList.add("hidden");
    $("btnFileManager").classList.remove("active");
    $("hudHostName").textContent = `${authOk.device_name || targetLabel}`;
    $("hudTransportBadge").textContent = transportLabel;
    $("hudTransportBadge").className = transportLabel.includes("P2P") || transportLabel === "LAN" ? "chip chip-ok" : "chip chip-info";
    $("hudPreset").value = authOk.stream_config?.preset || $("selectPreset").value;

    const monSel = $("hudMonitor");
    monSel.innerHTML = (authOk.monitors || [])
      .map((m) => `<option value="${m.index}">Display ${m.index + 1} (${m.width}×${m.height})</option>`)
      .join("");
    monSel.value = String(authOk.active_monitor || 0);
    $("canvasStage").focus();

    const sendPing = () => {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        const buf = new ArrayBuffer(9);
        const dv = new DataView(buf);
        dv.setUint8(0, BIN_PING);
        dv.setFloat64(1, performance.now(), false);
        state.ws.send(buf);
      }
    };
    sendPing();
    clearInterval(state.pingTimer);
    state.pingTimer = setInterval(sendPing, 1000);
  }

  function cleanupViewer() {
    clearInterval(state.pingTimer);
    state.pingTimer = null;
    state.connected = false;
    state.lastCursorHash = "";
    canvas.style.cursor = "default";
    setConnectingUI(false);
    destroyDecoder();
    if (document.pointerLockElement) document.exitPointerLock();
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    $("viewerView").classList.add("hidden");
    $("dashboardView").classList.remove("hidden");
    refreshDashboard();
  }

  function disconnectRemote() {
    if (state.ws) {
      sendJson({ type: "release_all" });
      state.ws.close();
      state.ws = null;
    }
    cleanupViewer();
  }

  // ==================== 3DS MAX / AUTOCAD INPUT HANDLER ====================
  function getNormalizedCoords(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return { nx: 0.5, ny: 0.5 };
    return {
      nx: Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)),
      ny: Math.max(0, Math.min(1, (clientY - rect.top) / rect.height)),
    };
  }

  function sendBinaryMouseMove(mode, nx, ny, dx, dy) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
    const buf = new ArrayBuffer(14);
    const dv = new DataView(buf);
    dv.setUint8(0, BIN_MOUSE_MOVE);
    dv.setUint8(1, mode);
    dv.setFloat32(2, nx, false);
    dv.setFloat32(6, ny, false);
    dv.setInt16(10, Math.max(-32767, Math.min(32767, Math.round(dx))), false);
    dv.setInt16(12, Math.max(-32767, Math.min(32767, Math.round(dy))), false);
    state.ws.send(buf);
  }

  canvas.addEventListener("mousemove", (e) => {
    if (!state.connected) return;
    if (state.pointerLocked) {
      sendBinaryMouseMove(1, 0, 0, e.movementX, e.movementY);
    } else {
      state.pendingMouseMove = getNormalizedCoords(e.clientX, e.clientY);
      if (!state.mouseRaf) {
        state.mouseRaf = requestAnimationFrame(() => {
          state.mouseRaf = null;
          if (state.pendingMouseMove) {
            sendBinaryMouseMove(0, state.pendingMouseMove.nx, state.pendingMouseMove.ny, 0, 0);
            state.pendingMouseMove = null;
          }
        });
      }
    }
  });

  canvas.addEventListener("mousedown", (e) => {
    if (!state.connected) return;
    e.preventDefault();
    $("canvasStage").focus();
    const payload = { type: "mouse_button", button: e.button, down: true };
    if (!state.pointerLocked) {
      const c = getNormalizedCoords(e.clientX, e.clientY);
      payload.nx = c.nx;
      payload.ny = c.ny;
    }
    sendJson(payload);
  });

  window.addEventListener("mouseup", (e) => {
    if (!state.connected) return;
    if (e.target === canvas || state.pointerLocked) {
      e.preventDefault();
      sendJson({ type: "mouse_button", button: e.button, down: false });
    }
  });

  canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  canvas.addEventListener("auxclick", (e) => e.preventDefault());
  canvas.addEventListener("wheel", (e) => {
    if (!state.connected) return;
    e.preventDefault();
    sendJson({ type: "mouse_wheel", dx: e.deltaX === 0 ? 0 : e.deltaX > 0 ? 120 : -120, dy: e.deltaY === 0 ? 0 : e.deltaY > 0 ? -120 : 120 });
  }, { passive: false });

  async function pushLocalClipboardToHost() {
    if (!state.connected) return false;
    try {
      const txt = await navigator.clipboard.readText();
      if (txt) { sendJson({ type: "clipboard", text: txt }); return true; }
    } catch (_) {}
    return false;
  }

  window.addEventListener("keydown", (e) => {
    if (!state.connected) return;
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "SELECT")) return;
    if (e.code === "Escape" && state.pointerLocked) return;
    if ((e.ctrlKey || e.metaKey) && e.code === "KeyV") pushLocalClipboardToHost();
    e.preventDefault();
    sendJson({ type: "key", code: e.code, keyCode: e.keyCode, down: true });
  });

  window.addEventListener("keyup", (e) => {
    if (!state.connected) return;
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "SELECT")) return;
    e.preventDefault();
    sendJson({ type: "key", code: e.code, keyCode: e.keyCode, down: false });
  });

  window.addEventListener("blur", () => { if (state.connected) sendJson({ type: "release_all" }); });
  document.addEventListener("pointerlockchange", () => {
    state.pointerLocked = document.pointerLockElement === canvas;
    $("btn3dLock").classList.toggle("active", state.pointerLocked);
    $("lockHint").classList.toggle("hidden", !state.pointerLocked);
  });

  const stage = $("canvasStage");
  stage.addEventListener("dragover", (e) => { if (!state.connected) return; e.preventDefault(); $("dropOverlay").classList.remove("hidden"); });
  stage.addEventListener("dragleave", () => $("dropOverlay").classList.add("hidden"));
  stage.addEventListener("drop", (e) => {
    e.preventDefault();
    $("dropOverlay").classList.add("hidden");
    if (e.dataTransfer?.files?.length) sendFiles(e.dataTransfer.files);
  });

  // ==================== UI BINDINGS ====================
  function bindEyeToggle(btnId, inputId) {
    $(btnId).addEventListener("click", () => {
      const inp = $(inputId);
      inp.type = inp.type === "password" ? "text" : "password";
    });
  }

  function initBindings() {
    const tierLabel = { high: "Mạnh (HW Decode)", medium: "Trung bình (Auto)", low: "Yếu (Tự tối ưu)" }[state.clientGpu.tier];
    $("clientGpuBadge").textContent = `Client GPU: ${tierLabel}`;
    if (state.clientGpu.tier === "low") {
      $("clientGpuBadge").className = "chip chip-warn";
      $("selectPreset").value = "low_gpu_client";
      $("presetHint").textContent = PRESET_HINTS.low_gpu_client;
    }

    bindEyeToggle("btnTogglePersonalEye", "inputPersonalPwd");
    bindEyeToggle("btnTogglePartnerEye", "inputPartnerPwd");

    // Auto-format 9-digit IDs nicely when typing pure digits (still allowing URLs!)
    $("inputInternetTarget").addEventListener("input", (e) => {
      const raw = e.target.value;
      if (/^[\d\s]+$/.test(raw)) {
        const d = raw.replace(/\D/g, "").slice(0, 9);
        const parts = [d.slice(0, 3), d.slice(3, 6), d.slice(6, 9)].filter(Boolean);
        e.target.value = parts.join(" ");
      }
    });

    $("tabInternet").addEventListener("click", () => setConnectMode("internet"));
    $("tabLan").addEventListener("click", () => setConnectMode("lan"));
    $("selectPreset").addEventListener("change", (e) => { $("presetHint").textContent = PRESET_HINTS[e.target.value] || ""; });
    $("connectForm").addEventListener("submit", connectRemote);

    $("btnSaveOnly").addEventListener("click", async () => {
      const raw = (state.connectMode === "lan" ? $("inputLanTarget").value : $("inputInternetTarget").value).trim();
      if (!raw) { showConnectError("Vui lòng nhập ID hoặc địa chỉ IP trước khi lưu."); return; }
      const alias = $("inputSaveAlias").value.trim() || raw;
      await fetch("/api/connections", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: raw, mode: state.connectMode, label: alias, pinned: true }),
      });
      showToast(`Đã lưu "${alias}" vào danh bạ!`);
      refreshDashboard();
    });

    $("btnSelfTest").addEventListener("click", () => {
      if (!state.localState) return;
      setConnectMode("internet");
      $("inputInternetTarget").value = state.localState.formatted_id;
      $("inputPartnerPwd").value = state.localState.password;
      $("inputSaveAlias").value = `${state.localState.device_name} (WebRTC P2P Test)`;
      showToast("Đã điền sẵn ID 9 số nội bộ — bấm Kết nối ngay để test WebRTC P2P!");
    });

    $("btnCopyInternet").addEventListener("click", () => copyText($("myInternetCode").textContent, "Mã dự phòng"));
    $("btnCopyId").addEventListener("click", () => copyText($("myDeviceId").textContent, "ID 9 số"));
    $("btnCopyPwd").addEventListener("click", () => copyText($("myPassword").textContent, "Mật khẩu phiên"));
    $("btnCopyLan").addEventListener("click", () => copyText($("myLanAddress").textContent, "Địa chỉ LAN"));

    $("btnRotatePwd").addEventListener("click", async () => {
      const r = await fetch("/api/password/rotate", { method: "POST" });
      const d = await r.json();
      $("myPassword").textContent = d.password;
      showToast("Đã tạo mật khẩu phiên mới!");
    });

    $("btnSavePersonalPwd").addEventListener("click", async () => {
      const val = $("inputPersonalPwd").value.trim();
      if (val.length < 4) { showToast("Mật khẩu riêng nên có ít nhất 4 ký tự."); return; }
      await fetch("/api/password/personal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: val }) });
      showToast("Đã lưu mật khẩu riêng cố định!");
      refreshDashboard();
    });

    $("btnClearPersonalPwd").addEventListener("click", async () => {
      $("inputPersonalPwd").value = "";
      await fetch("/api/password/personal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: "" }) });
      showToast("Đã xóa mật khẩu riêng.");
      refreshDashboard();
    });

    $("chkAllowControl").addEventListener("change", async (e) => {
      await fetch("/api/control-toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ allow_control: e.target.checked }) });
      showToast(e.target.checked ? "Đã bật quyền điều khiển chuột/phím" : "Chế độ chỉ xem");
    });

    $("chkInternetTunnel").addEventListener("change", async (e) => {
      await fetch("/api/internet-toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: e.target.checked }) });
      showToast(e.target.checked ? "Đang bật đường hầm TLS dự phòng..." : "Đã tắt đường hầm TLS dự phòng");
      setTimeout(refreshDashboard, 600);
    });

    const openDownloads = () => fetch("/api/open-downloads", { method: "POST" });
    $("btnOpenDownloads").addEventListener("click", openDownloads);
    $("btnDrawerOpenLocal").addEventListener("click", openDownloads);

    $("btnOpenSettings").addEventListener("click", () => {
      if (!state.localState) return;
      $("cfgDeviceName").value = state.localState.device_name || "";
      $("cfgDirectoryUrl").value = state.localState.directory_url || "";
      $("cfgRelayUrl").value = state.localState.relay_url || "";
      $("cfgEncoder").value = state.localState.preferred_encoder || "auto";
      $("cfgCapture").value = state.localState.preferred_capture || "auto";
      $("settingsModal").classList.remove("hidden");
    });
    const closeSettings = () => $("settingsModal").classList.add("hidden");
    $("btnCloseSettings").addEventListener("click", closeSettings);
    $("btnCancelSettings").addEventListener("click", closeSettings);
    $("btnSaveSettings").addEventListener("click", async () => {
      await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          device_name: $("cfgDeviceName").value,
          directory_url: $("cfgDirectoryUrl").value,
          relay_url: $("cfgRelayUrl").value,
          preferred_encoder: $("cfgEncoder").value,
          preferred_capture: $("cfgCapture").value,
        }),
      });
      closeSettings();
      showToast("Đã lưu cài đặt!");
      setTimeout(refreshDashboard, 400);
    });

    $("btnDisconnect").addEventListener("click", disconnectRemote);
    $("hudMonitor").addEventListener("change", (e) => sendJson({ type: "switch_monitor", index: Number(e.target.value) }));
    $("hudPreset").addEventListener("change", (e) => sendJson({ type: "set_stream_config", preset: e.target.value }));
    $("btn3dLock").addEventListener("click", () => { if (state.pointerLocked) document.exitPointerLock(); else canvas.requestPointerLock?.(); });
    $("btnSyncClip").addEventListener("click", async () => {
      const ok = await pushLocalClipboardToHost();
      showToast(ok ? "Đã đồng bộ Clipboard sang máy đối tác" : "Clipboard trống hoặc chưa cấp quyền", true);
    });
    $("btnFullscreen").addEventListener("click", () => {
      if (document.fullscreenElement) document.exitFullscreen(); else $("viewerView").requestFullscreen?.();
    });

    const toggleFileDrawer = () => {
      const hidden = $("fileDrawer").classList.toggle("hidden");
      $("btnFileManager").classList.toggle("active", !hidden);
      if (!hidden) requestRemoteDir(state.fsCurrentPath);
    };
    $("btnFileManager").addEventListener("click", toggleFileDrawer);
    $("btnCloseFileDrawer").addEventListener("click", () => {
      $("fileDrawer").classList.add("hidden");
      $("btnFileManager").classList.remove("active");
    });
    $("btnUploadHere").addEventListener("click", () => $("fileInputHidden").click());
    $("fileInputHidden").addEventListener("change", (e) => { sendFiles(e.target.files); e.target.value = ""; });
    $("btnFsRoot").addEventListener("click", () => requestRemoteDir(""));
    $("btnFsUp").addEventListener("click", () => requestRemoteDir(state.fsParentPath));
    $("btnFsRefresh").addEventListener("click", () => requestRemoteDir(state.fsCurrentPath));
    $("btnFsMkdir").addEventListener("click", () => {
      if (!state.fsCurrentPath) { showToast("Hãy mở một ổ đĩa hoặc thư mục trước khi tạo thư mục mới.", true); return; }
      const name = prompt("Nhập tên thư mục mới trên máy đối tác:", "NewFolder");
      if (name && name.trim()) sendJson({ type: "fs_mkdir", path: state.fsCurrentPath, name: name.trim() });
    });

    const menu = $("hotkeysMenu");
    $("btnHotkeys").addEventListener("click", (e) => { e.stopPropagation(); menu.classList.toggle("hidden"); });
    document.addEventListener("click", () => menu.classList.add("hidden"));
    menu.querySelectorAll("[data-keys]").forEach((btn) => {
      btn.addEventListener("click", () => {
        sendJson({ type: "hotkey", codes: btn.dataset.keys.split(",") });
        menu.classList.add("hidden");
        $("canvasStage").focus();
      });
    });
    $("btnReleaseKeys").addEventListener("click", () => { sendJson({ type: "release_all" }); showToast("Đã nhả tất cả phím bổ trợ", true); });
  }

  window.__uvDebug = () => ({
    connected: state.connected,
    transport: state.transportLabel,
    rttMs: state.rttMs,
    totalDecodedFrames: state.totalDecodedFrames,
    decoderMode: state.decoderModeLabel,
    cursorHash: state.lastCursorHash,
    canvasSize: [canvas.width, canvas.height],
    clientGpu: state.clientGpu,
  });

  initBindings();
  probeWebCodecsCapabilities(state.clientGpu);
  refreshDashboard();
  loadSystemReport();
  setInterval(() => { if (!state.connected) refreshDashboard(); }, 3000);
})();
