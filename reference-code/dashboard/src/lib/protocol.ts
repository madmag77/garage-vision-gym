import type { LiveState } from "./types";

export type Camera = "side" | "front";
export const CAMERAS: Record<number, Camera> = { 1: "side", 2: "front" };

export type Incoming = { kind: "state"; state: LiveState } | { kind: "preview"; camera: Camera; jpeg: Uint8Array };

/** A WS /live message: a JSON state snapshot, or a preview frame (camera byte + JPEG). */
export function decode(data: string | ArrayBuffer): Incoming | null {
  if (typeof data !== "string") {
    const bytes = new Uint8Array(data);
    const camera = CAMERAS[bytes[0]];
    return camera && bytes.length > 1 ? { kind: "preview", camera, jpeg: bytes.subarray(1) } : null;
  }
  try {
    const msg = JSON.parse(data);
    return msg?.type === "state" && msg.state ? { kind: "state", state: msg.state as LiveState } : null;
  } catch {
    return null;
  }
}

export function backoffMs(attempt: number): number {
  return Math.min(10_000, 500 * 2 ** attempt);
}

export const authMessage = (token: string): string => JSON.stringify({ type: "auth", token });
export const previewMessage = (cameras: Camera[]): string => JSON.stringify({ type: "preview", cameras });
export const seenMessage = (t: number): string => JSON.stringify({ type: "seen", t });
export const PING = JSON.stringify({ type: "ping" }); // core answers {"type": "pong"} (ws.py)

export function liveUrl(loc: { protocol: string; host: string }): string {
  return `${loc.protocol === "https:" ? "wss" : "ws"}://${loc.host}/live`;
}
