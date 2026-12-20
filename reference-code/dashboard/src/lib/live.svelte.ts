import { authMessage, backoffMs, type Camera, decode, PING, previewMessage, seenMessage } from "./protocol";
import type { LiveState } from "./types";

/** The heartbeat: a ping every PING_EVERY_MS (core answers with a pong), and a connection that brought no message at
 * all for DEAD_AFTER_MS is dead (a Wi-Fi drop or a suspended box can leave a socket open with nothing behind it, and
 * the browser may not notice for minutes). Checked every HEARTBEAT_TICK_MS. */
export const PING_EVERY_MS = 15_000;
export const DEAD_AFTER_MS = 35_000;
const HEARTBEAT_TICK_MS = 5_000;

/** WS /live: the latest state, preview images (object URLs) and the connection, as Svelte state. Reconnects with
 * backoff; reloads the page when core serves a new dashboard build; acks each new rep once it is on screen.
 * Previews are asked for only while a preview pane shows them (showCameras), so the Pi decodes nothing it hides.
 * A connection silent for DEAD_AFTER_MS is dropped and reconnected; a lost connection drops the (frozen) previews. */
export class Live {
  state: LiveState | null = $state(null);
  connected = $state(false);
  previews: Partial<Record<Camera, string>> = $state({});
  offsetMs = 0; // server clock - this clock

  private url: string;
  private token: string;
  private onUnauthorized: () => void;
  private ws: WebSocket | null = null;
  private attempt = 0;
  private version: string | null = null;
  private cameras: Camera[] = [];
  private lastRep: number | null = null;
  private primed = false; // this connection's first state came: later new reps are acked
  private stopped = false;
  private retry: ReturnType<typeof setTimeout> | undefined;
  private heartbeat: ReturnType<typeof setInterval> | undefined;
  private lastMessage = 0;
  private lastPing = 0;

  constructor(url: string, token: string, onUnauthorized: () => void) {
    this.url = url;
    this.token = token;
    this.onUnauthorized = onUnauthorized;
  }

  start(): void {
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    clearTimeout(this.retry);
    clearInterval(this.heartbeat);
    this.ws?.close();
  }

  /** Core's clock, for timers that count from server timestamps. */
  now(): number {
    return Date.now() + this.offsetMs;
  }

  showCameras(cameras: Camera[]): void {
    this.cameras = cameras;
    for (const camera of Object.keys(this.previews) as Camera[]) {
      if (!cameras.includes(camera)) this.dropPreview(camera); // no stale picture when it comes back
    }
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(previewMessage(cameras));
  }

  private connect(): void {
    const ws = new WebSocket(this.url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => {
      ws.send(authMessage(this.token));
      ws.send(previewMessage(this.cameras));
      this.connected = true;
      this.attempt = 0;
      this.primed = false;
      this.lastMessage = this.lastPing = Date.now();
      clearInterval(this.heartbeat);
      this.heartbeat = setInterval(() => this.beat(ws), HEARTBEAT_TICK_MS);
    };
    ws.onmessage = (event) => {
      this.lastMessage = Date.now();
      const msg = decode(event.data);
      if (msg?.kind === "state") this.onState(msg.state, ws);
      else if (msg?.kind === "preview" && this.cameras.includes(msg.camera)) this.onPreview(msg.camera, msg.jpeg);
    };
    ws.onclose = (event) => {
      this.lost(ws);
      if (event.code === 4401) {
        this.onUnauthorized();
        return;
      }
      this.reconnect();
    };
  }

  private beat(ws: WebSocket): void {
    const now = Date.now();
    if (now - this.lastMessage >= DEAD_AFTER_MS) {
      ws.onopen = ws.onmessage = ws.onclose = null; // its close event, whenever it comes, is not ours to handle
      ws.close();
      this.lost(ws);
      this.reconnect();
    } else if (now - this.lastPing >= PING_EVERY_MS && ws.readyState === WebSocket.OPEN) {
      this.lastPing = now;
      ws.send(PING);
    }
  }

  private lost(ws: WebSocket): void {
    clearInterval(this.heartbeat);
    this.connected = false;
    if (this.ws === ws) this.ws = null;
    for (const camera of Object.keys(this.previews) as Camera[]) this.dropPreview(camera); // no frozen picture
  }

  private reconnect(): void {
    if (!this.stopped) this.retry = setTimeout(() => this.connect(), backoffMs(this.attempt++));
  }

  private onState(state: LiveState, ws: WebSocket): void {
    if (this.version !== null && state.version !== this.version) {
      location.reload(); // a new dashboard build
      return;
    }
    this.version = state.version;
    this.offsetMs = Date.parse(state.server_time) - Date.now();
    this.state = state;
    if (state.session === null) for (const camera of Object.keys(this.previews) as Camera[]) this.dropPreview(camera);
    const rep = state.last_rep_t;
    const first = !this.primed; // a rep already in the first state after (re)connecting is old news, not a sample
    this.primed = true;
    if (rep !== null && rep !== this.lastRep) {
      this.lastRep = rep;
      if (first) return;
      // after the frame that shows it: capture -> dashboard latency (core's GET /internal/latency)
      requestAnimationFrame(() =>
        setTimeout(() => {
          if (ws.readyState === WebSocket.OPEN) ws.send(seenMessage(rep));
        }, 0),
      );
    }
  }

  private onPreview(camera: Camera, jpeg: Uint8Array): void {
    const old = this.previews[camera];
    this.previews[camera] = URL.createObjectURL(new Blob([jpeg as BlobPart], { type: "image/jpeg" }));
    if (old) URL.revokeObjectURL(old);
  }

  private dropPreview(camera: Camera): void {
    const old = this.previews[camera];
    delete this.previews[camera];
    if (old) URL.revokeObjectURL(old);
  }
}
