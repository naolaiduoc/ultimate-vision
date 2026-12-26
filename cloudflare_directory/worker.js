/**
 * Ultimate Vision — Cloudflare Workers 9-Digit Directory & WebRTC P2P Signaling Server
 *
 * Production-grade Durable Object per 9-digit Device ID with WebSocket Hibernation:
 * - Zero idle CPU duration billing on Cloudflare Free Tier
 * - Instant 20ms push of WebRTC SDP Offers to online Hosts
 * - Persistent host metadata across hibernation via WebSocket attachments + SQLite storage
 * - Video traffic NEVER passes through Cloudflare (direct LAN or direct UDP WebRTC P2P!)
 */

import { DurableObject } from "cloudflare:workers";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

function jsonResp(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS },
  });
}

export class UVHostDO extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
  }

  _getActiveHostSocket() {
    const sockets = this.ctx.getWebSockets();
    return sockets.length > 0 ? sockets[sockets.length - 1] : null;
  }

  async _getHostInfo() {
    const ws = this._getActiveHostSocket();
    if (ws) {
      const att = ws.deserializeAttachment();
      if (att && att.device_id) return att;
    }
    const stored = await this.ctx.storage.get("host_info");
    if (stored && Date.now() - stored.updated_at <= 120_000) {
      return stored;
    }
    return null;
  }

  async fetch(request) {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const url = new URL(request.url);
    const path = url.pathname;

    // 1. Host persistent WebSocket with Cloudflare Hibernation API
    if (path.startsWith("/ws-host/")) {
      const devId = path.slice("/ws-host/".length).replace(/\D/g, "");
      if (devId.length !== 9) return jsonResp({ error: "Invalid 9-digit ID" }, 400);

      // Close stale host connections for this device ID
      for (const old of this.ctx.getWebSockets()) {
        try { old.close(1000, "replaced"); } catch (_) {}
      }

      const pair = new WebSocketPair();
      const [client, server] = Object.values(pair);
      this.ctx.acceptWebSocket(server, [devId]);
      server.serializeAttachment({
        device_id: devId,
        name: "Ultimate Vision Host",
        lan_ips: [],
        host_port: 19777,
        tunnel_wss: "",
        updated_at: Date.now(),
      });
      return new Response(null, { status: 101, webSocket: client });
    }

    // 2. HTTP Registration fallback
    if (path === "/api/register" && request.method === "POST") {
      const body = await request.json();
      const devId = String(body.device_id || "").replace(/\D/g, "");
      if (devId.length !== 9) return jsonResp({ error: "Invalid 9-digit ID" }, 400);
      const info = {
        device_id: devId,
        name: String(body.name || "Ultimate Vision Host"),
        lan_ips: Array.isArray(body.lan_ips) ? body.lan_ips : [],
        host_port: Number(body.host_port || 19777),
        tunnel_wss: String(body.tunnel_wss || ""),
        updated_at: Date.now(),
      };
      await this.ctx.storage.put("host_info", info);
      return jsonResp({ ok: true, device_id: devId });
    }

    // 3. Client 9-digit ID Lookup
    if (path.startsWith("/api/lookup/")) {
      const devId = path.slice("/api/lookup/".length).replace(/\D/g, "");
      const info = await this._getHostInfo();
      if (!info) {
        return jsonResp({ online: false, message: `ID ${devId} hiện không trực tuyến.` }, 404);
      }
      return jsonResp({ online: true, ...info });
    }

    // 4. Client submits WebRTC SDP Offer -> instant push over hibernated Host WebSocket!
    if (path.startsWith("/api/signal/") && path.endsWith("/offer") && request.method === "POST") {
      const devId = path.slice("/api/signal/".length, -"/offer".length).replace(/\D/g, "");
      const info = await this._getHostInfo();
      if (!info) {
        return jsonResp({ error: `ID ${devId} hiện không trực tuyến.` }, 404);
      }
      const body = await request.json();
      const offer = {
        call_id: String(body.call_id || ""),
        sdp: String(body.sdp || ""),
        sdp_type: String(body.type || "offer"),
        created_at: Date.now(),
      };
      const ws = this._getActiveHostSocket();
      if (ws) {
        ws.send(JSON.stringify({ type: "webrtc_offer", ...offer }));
      } else {
        const list = (await this.ctx.storage.get("pending_offers")) || [];
        const fresh = list.filter((o) => Date.now() - o.created_at <= 45_000);
        fresh.push(offer);
        await this.ctx.storage.put("pending_offers", fresh);
      }
      return jsonResp({ ok: true, call_id: offer.call_id });
    }

    // 5. Host HTTP poll fallback
    if (path.startsWith("/api/signal/") && path.endsWith("/poll")) {
      const list = (await this.ctx.storage.get("pending_offers")) || [];
      await this.ctx.storage.delete("pending_offers");
      const fresh = list.filter((o) => Date.now() - o.created_at <= 45_000);
      return jsonResp({ offers: fresh });
    }

    // 6. WebRTC SDP Answer POST/GET
    if (path.startsWith("/api/signal/") && path.endsWith("/answer")) {
      const callId = path.slice("/api/signal/".length, -"/answer".length);
      const key = `ans:${callId}`;
      if (request.method === "POST") {
        const body = await request.json();
        await this.ctx.storage.put(key, {
          sdp: String(body.sdp || ""),
          type: String(body.type || "answer"),
          created_at: Date.now(),
        });
        return jsonResp({ ok: true });
      }
      const ans = await this.ctx.storage.get(key);
      if (!ans || Date.now() - ans.created_at > 45_000) {
        return jsonResp({ ready: false });
      }
      await this.ctx.storage.delete(key);
      return jsonResp({ ready: true, sdp: ans.sdp, type: ans.type });
    }

    return jsonResp({ error: "Not found" }, 404);
  }

  async webSocketMessage(ws, message) {
    if (typeof message !== "string") return;
    try {
      const msg = JSON.parse(message);
      const tags = this.ctx.getTags(ws);
      const devId = tags[0] || "";

      if (msg.type === "register" && devId.length === 9) {
        const info = {
          device_id: devId,
          name: String(msg.name || "Ultimate Vision Host"),
          lan_ips: Array.isArray(msg.lan_ips) ? msg.lan_ips : [],
          host_port: Number(msg.host_port || 19777),
          tunnel_wss: String(msg.tunnel_wss || ""),
          updated_at: Date.now(),
        };
        ws.serializeAttachment(info);
        await this.ctx.storage.put("host_info", info);
        ws.send(JSON.stringify({ type: "registered", device_id: devId }));
      } else if (msg.type === "webrtc_answer" && msg.call_id) {
        await this.ctx.storage.put(`ans:${String(msg.call_id)}`, {
          sdp: String(msg.sdp || ""),
          type: String(msg.type_sdp || "answer"),
          created_at: Date.now(),
        });
      } else if (msg.type === "ping") {
        const cur = ws.deserializeAttachment();
        if (cur) {
          cur.updated_at = Date.now();
          ws.serializeAttachment(cur);
        }
        ws.send(JSON.stringify({ type: "pong" }));
      }
    } catch (_) {}
  }

  async webSocketClose(ws) {
    try { ws.close(); } catch (_) {}
    if (this.ctx.getWebSockets().length === 0) {
      await this.ctx.storage.delete("host_info");
    }
  }

  async webSocketError(ws) {
    try { ws.close(); } catch (_) {}
  }
}

function extractDeviceIdForRoute(path, bodyDeviceId = "") {
  if (path.startsWith("/ws-host/")) return path.slice("/ws-host/".length).replace(/\D/g, "");
  if (path.startsWith("/api/lookup/")) return path.slice("/api/lookup/".length).replace(/\D/g, "");
  if (path.startsWith("/api/signal/") && path.endsWith("/offer")) {
    return path.slice("/api/signal/".length, -"/offer".length).replace(/\D/g, "");
  }
  if (path.startsWith("/api/signal/") && path.endsWith("/poll")) {
    return path.slice("/api/signal/".length, -"/poll".length).replace(/\D/g, "");
  }
  if (path.startsWith("/api/signal/") && path.endsWith("/answer")) {
    // call_id format: "<9-digit-device-id>_<random>"
    const callId = path.slice("/api/signal/".length, -"/answer".length);
    const prefix = callId.split("_")[0].replace(/\D/g, "");
    if (prefix.length === 9) return prefix;
  }
  return String(bodyDeviceId || "").replace(/\D/g, "");
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/" || path === "/health") {
      return jsonResp({
        status: "ok",
        service: "Ultimate Vision 9-Digit Directory & WebRTC P2P Signaling",
        engine: "Cloudflare Durable Objects (WebSocket Hibernation)",
      });
    }

    let devId = extractDeviceIdForRoute(path);
    let forwardReq = request;

    if (!devId && path === "/api/register" && request.method === "POST") {
      const text = await request.text();
      try {
        const parsed = JSON.parse(text);
        devId = String(parsed.device_id || "").replace(/\D/g, "");
      } catch (_) {}
      forwardReq = new Request(request.url, { method: "POST", headers: request.headers, body: text });
    }

    if (devId.length !== 9) {
      return jsonResp({ error: "Invalid or missing 9-digit device ID" }, 400);
    }

    const stub = env.UV_DIR.getByName(`host-${devId}`);
    return stub.fetch(forwardReq);
  },
};
