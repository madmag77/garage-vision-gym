import { describe, expect, it } from "vitest";
import { authMessage, backoffMs, decode, liveUrl, previewMessage, seenMessage } from "../src/lib/protocol";

describe("protocol", () => {
  it("decodes state snapshots", () => {
    const msg = decode(JSON.stringify({ type: "state", state: { state: "idle", version: "abc" } }));
    expect(msg?.kind).toBe("state");
    expect(msg?.kind === "state" && msg.state.version).toBe("abc");
  });

  it("decodes preview frames: one camera byte, then the JPEG", () => {
    const msg = decode(new Uint8Array([0x02, 0xff, 0xd8, 0x01]).buffer);
    expect(msg).toEqual({ kind: "preview", camera: "front", jpeg: new Uint8Array([0xff, 0xd8, 0x01]) });
    expect(decode(new Uint8Array([0x09, 0xff]).buffer)).toBeNull();
    expect(decode("not json")).toBeNull();
    expect(decode(JSON.stringify({ type: "other" }))).toBeNull();
  });

  it("backs off reconnects up to 10 s", () => {
    expect([0, 1, 3, 10].map(backoffMs)).toEqual([500, 1000, 4000, 10000]);
  });

  it("builds client messages and the socket URL", () => {
    expect(authMessage("t")).toBe('{"type":"auth","token":"t"}');
    expect(previewMessage(["side"])).toBe('{"type":"preview","cameras":["side"]}');
    expect(seenMessage(12.5)).toBe('{"type":"seen","t":12.5}');
    expect(liveUrl({ protocol: "http:", host: "box:8090" })).toBe("ws://box:8090/live");
    expect(liveUrl({ protocol: "https:", host: "gym.example" })).toBe("wss://gym.example/live");
  });
});
