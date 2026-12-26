/* Ultimate Vision Mobile — Touch-First Remote Desktop Client (Android APK / iOS IPA / Mobile PWA) */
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
  const CLOUDFLARE_DIRECTORY_URL = "https://ultimate-vision-directory.ultimate-vision-remote.workers.dev";
  const STORAGE_KEY = "uv_mobile_saved_hosts_v1";

  const $ = (id) => document.getElementById(id);
  const canvas = $("mCanvas");
  const ctx = canvas.getContext("2d", { alpha: false });

  // Pure-JS SHA-256 fallback (works even over plain LAN HTTP on mobile!)
  async function sha256Hex(str) {
    if (window.crypto && window.crypto.subtle) {
      const h = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(str));
      return Array.from(new Uint8Array(h)).map((b) => b.toString(16).padStart(2, "0")).join("");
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

  function extractAvcCodec(bytes) {
    for (let i = 0; i < bytes.length - 6; i++) {
      if (bytes[i] === 0 && bytes[i + 1] === 0) {
        let s = -1;
        if (bytes[i + 2] === 1) s = i + 3;
        else if (bytes[i + 2] === 0 && bytes[i + 3] === 1) s = i + 4;
        if (s > 0 && s + 3 < bytes.length) {
          if ((bytes[s] & 0x1f) === 7) {
            return `avc1.${bytes[s+1].toString(16).padStart(2,"0")}${bytes[s+2].toString(16).padStart(2,"0")}${bytes[s+3].toString(16).padStart(2,"0")}`;
          }
          i = s;
        }
      }
    }
    return null;
  }

  const state = {
    mode: "internet",
    ws: null,
    connected: false,
    webcodecs: typeof window.VideoDecoder === "function",
    decoder: null,
    decKey: "",
    waitingKey: true,
    pingTimer: null,
    renderedFrames: 0,
    lastFpsTs: performance.now(),
    lastTileTs: 0,
    // Touch ergonomics
    touchMode: "trackpad", // trackpad | direct
    orbitActive: false,
    cursorNx: 0.5,
    cursorNy: 0.5,
    // File transfer
    fsPath: "",
    fsParent: "",
    dlMap: {},
  };

  function toast(msg) {
    const el = $("mToast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 2500);
  }

  function sendJson(o) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) state.ws.send(JSON.stringify(o));
  }

  function sendMove(nx, ny) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
    state.cursorNx = Math.max(0, Math.min(1, nx));
    state.cursorNy = Math.max(0, Math.min(1, ny));
    updateCursorDot();
    const buf = new ArrayBuffer(14);
    const dv = new DataView(buf);
    dv.setUint8(0, BIN_MOUSE_MOVE);
    dv.setUint8(1, 0);
    dv.setFloat32(2, state.cursorNx, false);
    dv.setFloat32(6, state.cursorNy, false);
    dv.setInt16(10, 0, false);
    dv.setInt16(12, 0, false);
    state.ws.send(buf);
  }

  function updateCursorDot() {
    const dot = $("mCursorDot");
    if (state.touchMode !== "trackpad" || !state.connected) {
      dot.classList.add("hidden");
      return;
    }
    const r = canvas.getBoundingClientRect();
    const sr = $("mStage").getBoundingClientRect();
    if (r.width <= 0) return;
    dot.classList.remove("hidden");
    dot.style.left = `${(r.left - sr.left) + state.cursorNx * r.width}px`;
    dot.style.top = `${(r.top - sr.top) + state.cursorNy * r.height}px`;
  }

  // ==================== SAVED HOSTS (localStorage) ====================
  function loadSaved() {
    try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]"); } catch (_) { return []; }
  }
  function saveHostEntry(target, mode, label) {
    const items = loadSaved().filter((x) => !(x.target === target && x.mode === mode));
    items.unshift({ target, mode, label: label || target });
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items.slice(0, 15)));
    renderSaved();
  }
  function renderSaved() {
    const items = loadSaved();
    const list = $("mSavedList");
    if (!items.length) {
      list.innerHTML = `<div class="m-saved-empty">Chưa có máy tính nào được lưu.</div>`;
      return;
    }
    list.innerHTML = items.map((it, i) => `
      <div class="m-saved-item" data-idx="${i}">
        <div>
          <div class="m-saved-name">${it.label}</div>
          <div class="m-saved-sub mono">${it.mode === "lan" ? "LAN" : "Internet"} • ${it.target}</div>
        </div>
        <button type="button" class="m-del-btn" data-del="${i}">
          <svg class="ic" viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
        </button>
      </div>`).join("");

    list.querySelectorAll(".m-saved-item").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-del]")) return;
        const it = items[Number(el.dataset.idx)];
        setTab(it.mode);
        $("mTarget").value = it.target;
        $("mAlias").value = it.label;
        $("mPassword").focus();
      });
    });
    list.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const cur = loadSaved();
        cur.splice(Number(btn.dataset.del), 1);
        localStorage.setItem(STORAGE_KEY, JSON.stringify(cur));
        renderSaved();
      });
    });
  }

  function setTab(mode) {
    state.mode = mode;
    $("mTabInternet").classList.toggle("active", mode === "internet");
    $("mTabLan").classList.toggle("active", mode === "lan");
    $("mTargetLabel").textContent = mode === "lan" ? "Địa chỉ IP:Port trong mạng LAN" : "ID máy tính (9 chữ số) — WebRTC P2P";
    $("mTarget").placeholder = mode === "lan" ? "VD: 192.168.1.50:19777" : "VD: 587 796 025";
  }

  // ==================== DECODER ====================
  function destroyDecoder() {
    if (state.decoder) { try { state.decoder.close(); } catch (_) {} state.decoder = null; }
    state.decKey = "";
    state.waitingKey = true;
  }

  function ensureDecoder(codec, w, h) {
    if (!state.webcodecs) return false;
    const k = `${codec}|${w}x${h}`;
    if (state.decoder && state.decKey === k && state.decoder.state === "configured") return true;
    destroyDecoder();
    state.decoder = new VideoDecoder({
      output: (frame) => {
        if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
          canvas.width = frame.displayWidth;
          canvas.height = frame.displayHeight;
        }
        ctx.drawImage(frame, 0, 0, canvas.width, canvas.height);
        frame.close();
        state.renderedFrames++;
        updateCursorDot();
      },
      error: () => {
        destroyDecoder();
        sendJson({ type: "set_stream_config", preset: "tile_safe" });
      },
    });
    try {
      state.decoder.configure({ codec, codedWidth: w, codedHeight: h, optimizeForLatency: true });
      state.decKey = k;
      state.waitingKey = true;
      return true;
    } catch (_) {
      destroyDecoder();
      return false;
    }
  }

  function handleH264(dv, buf) {
    const isKey = (dv.getUint8(1) & 1) !== 0;
    const w = dv.getUint16(6, false);
    const h = dv.getUint16(8, false);
    const ts = dv.getFloat64(10, false);
    const pay = new Uint8Array(buf, 18);
    if (isKey) {
      const codec = extractAvcCodec(pay) || "avc1.4d4028";
      if (!ensureDecoder(codec, w, h)) { sendJson({ type: "set_stream_config", preset: "tile_safe" }); return; }
      state.waitingKey = false;
    }
    if (!state.decoder || state.decoder.state !== "configured" || state.waitingKey) return;
    if (!isKey && state.decoder.decodeQueueSize > 2) return;
    try {
      state.decoder.decode(new EncodedVideoChunk({ type: isKey ? "key" : "delta", timestamp: Math.round(ts * 1000), data: pay }));
    } catch (_) { state.waitingKey = true; sendJson({ type: "request_keyframe" }); }
  }

  async function handleJpeg(dv, buf, isTile) {
    const w = dv.getUint16(6, false);
    const h = dv.getUint16(8, false);
    const pay = new Uint8Array(buf, isTile ? 26 : 18);
    try {
      const bmp = await createImageBitmap(new Blob([pay], { type: "image/jpeg" }));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      if (isTile) {
        ctx.drawImage(bmp, dv.getUint16(10, false), dv.getUint16(12, false), dv.getUint16(14, false), dv.getUint16(16, false));
        const ts = dv.getFloat64(18, false);
        if (Math.abs(ts - state.lastTileTs) > 2) { state.lastTileTs = ts; state.renderedFrames++; }
      } else {
        ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
        state.renderedFrames++;
      }
      bmp.close();
      updateCursorDot();
    } catch (_) {}
  }

  // ==================== WEBRTC P2P TRANSPORT FOR MOBILE ====================
  class MobileWebRTCAdapter {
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
          const full = this._feedBinary(ev.data);
          if (full && this.onmessage) this.onmessage({ data: full });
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
    get readyState() { return this.dc.readyState === "open" ? WebSocket.OPEN : WebSocket.CLOSED; }
    _feedBinary(buf) {
      if (buf.byteLength < 7) return buf;
      const dv = new DataView(buf);
      if (dv.getUint8(0) !== BIN_FRAG) return buf;
      const mid = dv.getUint16(1, false), idx = dv.getUint16(3, false), total = dv.getUint16(5, false);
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
        for (const c of entry.chunks) { merged.set(c, off); off += c.byteLength; }
        return merged.buffer;
      }
      return null;
    }
    send(data) {
      if (this.dc.readyState !== "open") return;
      if (typeof data === "string") { this.dc.send(data); return; }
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
        dv.setUint8(0, BIN_FRAG); dv.setUint16(1, mid, false); dv.setUint16(3, i, false); dv.setUint16(5, total, false);
        pkt.set(slice, 7);
        this.dc.send(pkt.buffer);
      }
    }
    close() { try { this.dc.close(); } catch (_) {} try { this.pc.close(); } catch (_) {} }
  }

  async function dialMobileWebRTCP2P(digitsOnly) {
    if (typeof RTCPeerConnection !== "function") throw new Error("No WebRTC");
    const pc = new RTCPeerConnection({
      iceServers: [
        { urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] },
        { urls: ["stun:stun.cloudflare.com:3478"] },
      ],
    });
    const dc = pc.createDataChannel("uv", { ordered: true });
    const callId = `${digitsOnly}_${Math.random().toString(36).slice(2, 10)}`;
    let rejectOpen, timer = null;
    const openPromise = new Promise((resolve, reject) => {
      rejectOpen = reject;
      dc.onopen = () => { if (timer) clearTimeout(timer); resolve(new MobileWebRTCAdapter(pc, dc)); };
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed") { if (timer) clearTimeout(timer); try { pc.close(); } catch (_) {} reject(new Error("ICE failed")); }
      };
    });
    await pc.setLocalDescription(await pc.createOffer());
    if (pc.iceGatheringState !== "complete") {
      await new Promise((res) => {
        const t = setTimeout(res, 2000);
        pc.onicegatheringstatechange = () => { if (pc.iceGatheringState === "complete") { clearTimeout(t); res(); } };
      });
    }
    const r = await fetch(`${CLOUDFLARE_DIRECTORY_URL}/api/signal/${digitsOnly}/offer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ call_id: callId, sdp: pc.localDescription.sdp, type: pc.localDescription.type }),
    });
    if (!r.ok) { pc.close(); throw new Error("Offer failed"); }
    const deadline = performance.now() + 6500;
    let answered = false;
    while (performance.now() < deadline) {
      const ar = await fetch(`${CLOUDFLARE_DIRECTORY_URL}/api/signal/${callId}/answer`);
      const d = await ar.json();
      if (d.ready && d.sdp) {
        await pc.setRemoteDescription({ type: d.type || "answer", sdp: d.sdp });
        answered = true;
        break;
      }
      await new Promise((res) => setTimeout(res, 220));
    }
    if (!answered) { pc.close(); throw new Error("No answer"); }
    if (dc.readyState === "open") return new MobileWebRTCAdapter(pc, dc);
    timer = setTimeout(() => { try { pc.close(); } catch (_) {} rejectOpen(new Error("P2P timeout")); }, 6500);
    return await openPromise;
  }

  // ==================== CONNECTION ====================
  function buildWsUrl(rawTarget) {
    const t = rawTarget.trim();
    if (!t) return null;
    if (/^wss?:\/\//i.test(t)) return t.endsWith("/ws") ? t : `${t.replace(/\/+$/, "")}/ws`;
    if (/^https?:\/\//i.test(t)) return `${t.replace(/^http/i, "ws").replace(/\/+$/, "")}/ws`;
    if (state.mode === "lan") {
      const hp = t.includes(":") ? t : `${t}:19777`;
      return `ws://${hp}/ws`;
    }
    const host = t.includes(".") ? t : `${t}.free.pinggy.net`;
    return `wss://${host}/ws`;
  }

  function bindMobileTransport(ws, target, pwd, alias, preset) {
    state.ws = ws;
    ws.onmessage = async (ev) => {
      if (ev.data instanceof ArrayBuffer) {
        const dv = new DataView(ev.data);
        const bt = dv.getUint8(0);
        if (bt === BIN_H264_FRAME) handleH264(dv, ev.data);
        else if (bt === BIN_JPEG_FULL) await handleJpeg(dv, ev.data, false);
        else if (bt === BIN_JPEG_TILE) await handleJpeg(dv, ev.data, true);
        else if (bt === BIN_FILE_DOWN_CHUNK) handleDownloadChunk(ev.data);
        else if (bt === BIN_PONG && ev.data.byteLength >= 9) {
          $("mRtt").textContent = Math.max(1, performance.now() - dv.getFloat64(1, false)).toFixed(0);
        }
        return;
      }
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (msg.type === "auth_error" || msg.type === "relay_error") {
        $("mError").textContent = msg.message || "Sai mật khẩu hoặc không kết nối được.";
        $("mError").classList.remove("hidden");
        ws.close();
      } else if (msg.type === "auth_challenge") {
        const [dCi, dEx] = await Promise.all([sha256Hex(`${msg.nonce}:${pwd.toUpperCase()}`), sha256Hex(`${msg.nonce}:${pwd}`)]);
        ws.send(JSON.stringify({
          type: "auth_response",
          digest: dCi,
          digest_exact: dEx,
          capabilities: { webcodecs_h264: state.webcodecs, gpu_tier: "low", preset },
        }));
      } else if (msg.type === "auth_ok") {
        state.connected = true;
        saveHostEntry(target, state.mode, alias || msg.device_name || target);
        $("mConnectView").classList.add("hidden");
        $("mViewerView").classList.remove("hidden");
        $("mHostTitle").textContent = msg.device_name || target;
        $("mHudMon").innerHTML = (msg.monitors || []).map((m) => `<option value="${m.index}">MH ${m.index + 1}</option>`).join("");
        clearInterval(state.pingTimer);
        state.pingTimer = setInterval(() => {
          if (state.ws && state.ws.readyState === WebSocket.OPEN) {
            const b = new ArrayBuffer(9);
            const d = new DataView(b);
            d.setUint8(0, BIN_PING);
            d.setFloat64(1, performance.now(), false);
            state.ws.send(b);
          }
        }, 1200);
        updateCursorDot();
      } else if (msg.type === "cursor_shape") {
        const dot = $("mCursorDot");
        if (msg.visible && msg.png) {
          dot.style.backgroundImage = `url("${msg.png}")`;
          dot.style.backgroundSize = "contain";
          dot.style.backgroundRepeat = "no-repeat";
          dot.style.width = `${Math.min(40, Math.max(20, msg.w || 28))}px`;
          dot.style.height = `${Math.min(40, Math.max(20, msg.h || 28))}px`;
          dot.style.border = "none";
          dot.style.backgroundColor = "transparent";
          dot.style.borderRadius = "0";
          dot.style.transform = `translate(-${msg.hx || 0}px, -${msg.hy || 0}px)`;
        }
      } else if (msg.type === "telemetry") {
        const now = performance.now();
        const dt = (now - state.lastFpsTs) / 1000;
        if (dt >= 0.6) {
          $("mFps").textContent = (state.renderedFrames / dt).toFixed(0);
          state.renderedFrames = 0;
          state.lastFpsTs = now;
        }
      } else if (msg.type === "fs_list_result") {
        renderFsList(msg);
      } else if (msg.type === "file_saved") {
        toast("Đã gửi file lên PC thành công!");
        $("mFsProg").classList.add("hidden");
        if (!$("mFileSheet").classList.contains("hidden")) sendJson({ type: "fs_list", path: state.fsPath });
      } else if (msg.type === "file_down_start") {
        state.dlMap[msg.file_id] = { name: msg.name, size: msg.size || 0, received: 0, parts: [] };
        $("mFsProg").classList.remove("hidden");
        $("mFsProgTxt").textContent = `Đang tải: ${msg.name}`;
      } else if (msg.type === "file_down_end") {
        finishMobileDownload(msg.file_id);
      }
    };
    ws.onerror = () => {
      if (!state.connected) {
        $("mError").textContent = "Không kết nối được tới máy tính. Kiểm tra ID 9 số/IP và mạng.";
        $("mError").classList.remove("hidden");
      }
    };
    ws.onclose = () => {
      clearInterval(state.pingTimer);
      state.connected = false;
      destroyDecoder();
      $("mBtnConnect").disabled = false;
      $("mBtnConnectTxt").textContent = "Kết nối ngay";
      $("mViewerView").classList.add("hidden");
      $("mConnectView").classList.remove("hidden");
    };
  }

  async function connect(e) {
    e.preventDefault();
    $("mError").classList.add("hidden");
    const target = $("mTarget").value.trim();
    const pwd = $("mPassword").value.trim();
    const alias = $("mAlias").value.trim();
    const preset = $("mPreset").value;

    if (!target) { $("mError").textContent = "Vui lòng nhập ID 9 số hoặc IP máy tính."; $("mError").classList.remove("hidden"); return; }
    if (!pwd) { $("mError").textContent = "Vui lòng nhập mật khẩu."; $("mError").classList.remove("hidden"); return; }

    $("mBtnConnect").disabled = true;
    destroyDecoder();

    // 9-Digit ID via Cloudflare Directory -> Direct WebRTC P2P!
    const digitsOnly = target.replace(/\s+/g, "");
    if (state.mode === "internet" && /^\d{9}$/.test(digitsOnly)) {
      const fmtId = `${digitsOnly.slice(0,3)} ${digitsOnly.slice(3,6)} ${digitsOnly.slice(6)}`;
      $("mBtnConnectTxt").textContent = `Đang tìm ID ${fmtId}...`;
      try {
        const lr = await fetch(`${CLOUDFLARE_DIRECTORY_URL}/api/lookup/${digitsOnly}`);
        const lookup = await lr.json();
        if (!lr.ok || !lookup.online) {
          throw new Error(lookup.message || `ID ${fmtId} hiện không trực tuyến.`);
        }
        $("mBtnConnectTxt").textContent = "Đang kết nối WebRTC P2P...";
        try {
          const rtc = await dialMobileWebRTCP2P(digitsOnly);
          bindMobileTransport(rtc, fmtId, pwd, alias || lookup.name, preset);
          return;
        } catch (_) {
          if (lookup.tunnel_wss) {
            $("mBtnConnectTxt").textContent = "Đang thử đường hầm dự phòng...";
            const ws = new WebSocket(lookup.tunnel_wss);
            ws.binaryType = "arraybuffer";
            bindMobileTransport(ws, fmtId, pwd, alias || lookup.name, preset);
            return;
          }
          throw new Error("Không thiết lập được P2P tới máy tính này.");
        }
      } catch (err) {
        $("mError").textContent = err.message || "Không tìm thấy ID trên Trạm danh bạ.";
        $("mError").classList.remove("hidden");
        $("mBtnConnect").disabled = false;
        $("mBtnConnectTxt").textContent = "Kết nối ngay";
        return;
      }
    }

    const wsUrl = buildWsUrl(target);
    if (!wsUrl) {
      $("mError").textContent = "Địa chỉ không hợp lệ.";
      $("mError").classList.remove("hidden");
      $("mBtnConnect").disabled = false;
      return;
    }
    $("mBtnConnectTxt").textContent = "Đang kết nối...";
    const ws = new WebSocket(wsUrl);
    ws.binaryType = "arraybuffer";
    bindMobileTransport(ws, target, pwd, alias, preset);
  }

  // ==================== TOUCH GESTURE ENGINE (TRACKPAD + DIRECT + 3D ORBIT) ====================
  let touchStartX = 0, touchStartY = 0, lastX = 0, lastY = 0, touchMoved = false, longPressTimer = null;
  let twoFingerLastY = 0;

  const stage = $("mStage");
  stage.addEventListener("touchstart", (e) => {
    if (!state.connected) return;
    e.preventDefault();
    if (e.touches.length === 1) {
      const t = e.touches[0];
      touchStartX = lastX = t.clientX;
      touchStartY = lastY = t.clientY;
      touchMoved = false;

      if (state.orbitActive) {
        sendJson({ type: "key", code: "AltLeft", keyCode: 18, down: true });
        sendJson({ type: "mouse_button", button: 1, down: true, nx: state.cursorNx, ny: state.cursorNy });
        return;
      }

      if (state.touchMode === "direct") {
        const r = canvas.getBoundingClientRect();
        if (r.width > 0) sendMove((t.clientX - r.left) / r.width, (t.clientY - r.top) / r.height);
      }
      longPressTimer = setTimeout(() => {
        if (!touchMoved) {
          sendJson({ type: "mouse_button", button: 2, down: true, nx: state.cursorNx, ny: state.cursorNy });
          setTimeout(() => sendJson({ type: "mouse_button", button: 2, down: false }), 50);
          toast("Click phải");
          touchMoved = true;
        }
      }, 480);
    } else if (e.touches.length === 2) {
      clearTimeout(longPressTimer);
      twoFingerLastY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
    }
  }, { passive: false });

  stage.addEventListener("touchmove", (e) => {
    if (!state.connected) return;
    e.preventDefault();
    if (e.touches.length === 1) {
      const t = e.touches[0];
      const dx = t.clientX - lastX;
      const dy = t.clientY - lastY;
      if (Math.hypot(t.clientX - touchStartX, t.clientY - touchStartY) > 6) {
        touchMoved = true;
        clearTimeout(longPressTimer);
      }
      lastX = t.clientX;
      lastY = t.clientY;

      if (state.orbitActive || state.touchMode === "trackpad") {
        const r = canvas.getBoundingClientRect();
        const scaleX = 1.4 / Math.max(200, r.width);
        const scaleY = 1.4 / Math.max(150, r.height);
        sendMove(state.cursorNx + dx * scaleX, state.cursorNy + dy * scaleY);
      } else {
        const r = canvas.getBoundingClientRect();
        if (r.width > 0) sendMove((t.clientX - r.left) / r.width, (t.clientY - r.top) / r.height);
      }
    } else if (e.touches.length === 2) {
      const cy = (e.touches[0].clientY + e.touches[1].clientY) / 2;
      const diff = cy - twoFingerLastY;
      if (Math.abs(diff) > 10) {
        twoFingerLastY = cy;
        sendJson({ type: "mouse_wheel", dx: 0, dy: diff > 0 ? 120 : -120 });
      }
    }
  }, { passive: false });

  stage.addEventListener("touchend", (e) => {
    if (!state.connected) return;
    clearTimeout(longPressTimer);
    if (state.orbitActive && e.touches.length === 0) {
      sendJson({ type: "mouse_button", button: 1, down: false });
      sendJson({ type: "key", code: "AltLeft", keyCode: 18, down: false });
      return;
    }
    if (!touchMoved && e.changedTouches.length === 1) {
      sendJson({ type: "mouse_button", button: 0, down: true, nx: state.cursorNx, ny: state.cursorNy });
      setTimeout(() => sendJson({ type: "mouse_button", button: 0, down: false }), 40);
    }
  });

  // ==================== 2-WAY MOBILE FILE TRANSFER ====================
  function renderFsList(msg) {
    state.fsPath = msg.path || "";
    state.fsParent = msg.parent || "";
    $("mFsPath").textContent = msg.path || "Ổ đĩa & Thư mục trên PC";
    const items = msg.items || [];
    if (!items.length) {
      $("mFsList").innerHTML = `<div class="m-saved-empty">${msg.error || "Thư mục trống"}</div>`;
      return;
    }
    $("mFsList").innerHTML = items.map((it, i) => `
      <div class="m-fs-row" data-fi="${i}">
        <span class="m-fs-name">${it.is_dir ? "▸ " : ""}${it.name}</span>
        ${it.is_dir ? `<span class="m-saved-sub">Mở</span>` : `<button type="button" class="m-fs-dl" data-dl="${i}">Tải về</button>`}
      </div>`).join("");

    $("mFsList").querySelectorAll(".m-fs-row").forEach((row) => {
      row.addEventListener("click", (e) => {
        const it = items[Number(row.dataset.fi)];
        if (e.target.closest("[data-dl]")) {
          e.stopPropagation();
          const fid = Math.random().toString(36).slice(2, 10).padEnd(8, "0");
          sendJson({ type: "fs_download", path: it.path, file_id: fid });
        } else if (it.is_dir) {
          sendJson({ type: "fs_list", path: it.path });
        }
      });
    });
  }

  function handleDownloadChunk(buf) {
    const fid = new TextDecoder().decode(new Uint8Array(buf, 1, 8));
    const dl = state.dlMap[fid];
    if (!dl) return;
    const chunk = new Uint8Array(buf, 9).slice();
    dl.parts.push(chunk);
    dl.received += chunk.byteLength;
    const pct = dl.size > 0 ? Math.min(100, Math.round((dl.received / dl.size) * 100)) : 50;
    $("mFsProgPct").textContent = `${pct}%`;
  }

  function finishMobileDownload(fid) {
    const dl = state.dlMap[fid];
    if (!dl) return;
    delete state.dlMap[fid];
    const blob = new Blob(dl.parts);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = dl.name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    $("mFsProg").classList.add("hidden");
    toast(`Đã tải về: ${dl.name}`);
  }

  async function uploadMobileFiles(files) {
    if (!state.connected || !files?.length) return;
    const enc = new TextEncoder();
    for (const file of files) {
      const fid = Math.random().toString(36).slice(2, 10).padEnd(8, "0");
      const fidB = enc.encode(fid).subarray(0, 8);
      $("mFsProg").classList.remove("hidden");
      $("mFsProgTxt").textContent = `Đang gửi: ${file.name}`;
      sendJson({ type: "file_start", file_id: fid, name: file.name, size: file.size, dest_dir: state.fsPath || "" });
      let off = 0;
      const chunkSz = 128 * 1024;
      while (off < file.size && state.ws?.readyState === WebSocket.OPEN) {
        const ab = await file.slice(off, off + chunkSz).arrayBuffer();
        const pkt = new Uint8Array(9 + ab.byteLength);
        pkt[0] = BIN_FILE_CHUNK;
        pkt.set(fidB, 1);
        pkt.set(new Uint8Array(ab), 9);
        state.ws.send(pkt.buffer);
        off += ab.byteLength;
        $("mFsProgPct").textContent = `${Math.min(100, Math.round((off / Math.max(1, file.size)) * 100))}%`;
        await new Promise((r) => setTimeout(r, 6));
      }
      sendJson({ type: "file_end", file_id: fid });
    }
  }

  // ==================== BINDINGS & AUTO-FILL ====================
  $("mCodecBadge").textContent = state.webcodecs ? "H.264 WebCodecs OK" : "Chế độ Tile 2D";
  $("mTabInternet").addEventListener("click", () => setTab("internet"));
  $("mTabLan").addEventListener("click", () => setTab("lan"));
  $("mBtnEye").addEventListener("click", () => {
    const p = $("mPassword");
    p.type = p.type === "password" ? "text" : "password";
  });
  $("mConnectForm").addEventListener("submit", connect);
  $("mBtnSave").addEventListener("click", () => {
    const t = $("mTarget").value.trim();
    if (!t) return;
    saveHostEntry(t, state.mode, $("mAlias").value.trim() || t);
    toast("Đã lưu máy tính!");
  });

  $("mBtnDisconnect").addEventListener("click", () => { sendJson({ type: "release_all" }); state.ws?.close(); });
  $("mHudMon").addEventListener("change", (e) => sendJson({ type: "switch_monitor", index: Number(e.target.value) }));
  $("mBtnTouchMode").addEventListener("click", () => {
    state.touchMode = state.touchMode === "trackpad" ? "direct" : "trackpad";
    $("mTouchModeLabel").textContent = state.touchMode === "trackpad" ? "Trackpad" : "Chạm trực tiếp";
    $("mBtnTouchMode").classList.toggle("active", state.touchMode === "trackpad");
    updateCursorDot();
    toast(state.touchMode === "trackpad" ? "Chế độ Bàn di chuột ảo (chính xác cao)" : "Chế độ Chạm trực tiếp");
  });
  $("mBtnLeftClick").addEventListener("click", () => {
    sendJson({ type: "mouse_button", button: 0, down: true, nx: state.cursorNx, ny: state.cursorNy });
    setTimeout(() => sendJson({ type: "mouse_button", button: 0, down: false }), 40);
  });
  $("mBtnRightClick").addEventListener("click", () => {
    sendJson({ type: "mouse_button", button: 2, down: true, nx: state.cursorNx, ny: state.cursorNy });
    setTimeout(() => sendJson({ type: "mouse_button", button: 2, down: false }), 40);
  });
  $("mBtnOrbit").addEventListener("click", () => {
    state.orbitActive = !state.orbitActive;
    $("mBtnOrbit").classList.toggle("active", state.orbitActive);
    toast(state.orbitActive ? "Bật xoay 3D (vuốt 1 ngón = Alt + Chuột giữa 3ds Max)" : "Tắt xoay 3D");
  });
  $("mBtnKeysSheet").addEventListener("click", () => {
    $("mKeysBar").classList.toggle("hidden");
    $("mBtnKeysSheet").classList.toggle("active", !$("mKeysBar").classList.contains("hidden"));
  });
  $("mKeysBar").querySelectorAll("[data-hk]").forEach((b) => {
    b.addEventListener("click", () => sendJson({ type: "hotkey", codes: b.dataset.hk.split(",") }));
  });

  // Virtual mobile keyboard bridge
  const kbd = $("mHiddenKbd");
  $("mBtnKbd").addEventListener("click", () => { kbd.value = ""; kbd.focus(); });
  kbd.addEventListener("input", () => {
    const val = kbd.value;
    kbd.value = "";
    for (const ch of val) {
      const upper = ch.toUpperCase();
      let code = "";
      let shift = false;
      if (/[A-Z]/.test(upper)) { code = `Key${upper}`; shift = ch === upper && ch !== ch.toLowerCase(); }
      else if (/[0-9]/.test(ch)) { code = `Digit${ch}`; }
      else if (ch === " ") { code = "Space"; }
      else if (ch === ".") { code = "Period"; }
      else if (ch === ",") { code = "Comma"; }
      else if (ch === "-") { code = "Minus"; }
      else if (ch === "/") { code = "Slash"; }
      if (code) {
        if (shift) sendJson({ type: "key", code: "ShiftLeft", keyCode: 16, down: true });
        sendJson({ type: "key", code, keyCode: upper.charCodeAt(0), down: true });
        sendJson({ type: "key", code, keyCode: upper.charCodeAt(0), down: false });
        if (shift) sendJson({ type: "key", code: "ShiftLeft", keyCode: 16, down: false });
      }
    }
  });
  kbd.addEventListener("keydown", (e) => {
    if (e.key === "Backspace") { sendJson({ type: "hotkey", codes: ["Backspace"] }); }
    else if (e.key === "Enter") { sendJson({ type: "hotkey", codes: ["Enter"] }); }
  });

  // File sheet
  $("mBtnFiles").addEventListener("click", () => {
    $("mFileSheet").classList.remove("hidden");
    sendJson({ type: "fs_list", path: state.fsPath });
  });
  $("mBtnCloseFiles").addEventListener("click", () => $("mFileSheet").classList.add("hidden"));
  $("mFsRoot").addEventListener("click", () => sendJson({ type: "fs_list", path: "" }));
  $("mFsUp").addEventListener("click", () => sendJson({ type: "fs_list", path: state.fsParent }));
  $("mBtnUpload").addEventListener("click", () => $("mFileInput").click());
  $("mFileInput").addEventListener("change", (e) => { uploadMobileFiles(e.target.files); e.target.value = ""; });

  // Auto-fill target when opened directly from Host's public Internet URL (https://xxx.pinggy.../mobile)
  if (location.protocol.startsWith("http") && !["localhost", "127.0.0.1"].includes(location.hostname)) {
    const isLan = /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(location.hostname);
    setTab(isLan ? "lan" : "internet");
    $("mTarget").value = location.host;
  }
  renderSaved();
})();
