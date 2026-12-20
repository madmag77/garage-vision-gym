import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEAD_AFTER_MS, Live, PING_EVERY_MS } from "../src/lib/live.svelte";

class FakeSocket {
  static OPEN = 1;
  static last: FakeSocket;
  readyState = 0;
  binaryType = "";
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string | ArrayBuffer }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) {
    FakeSocket.last = this;
  }
  send(data: string): void {
    this.sent.push(data);
  }
  closed = false;
  close(): void {
    this.closed = true;
    this.onclose?.({ code: 1000 });
  }
  open(): void {
    this.readyState = 1;
    this.onopen?.();
  }
  state(lastRepT: number | null, version = "v1"): void {
    const state = { state: "set", server_time: new Date().toISOString(), session: null, last_rep_t: lastRepT, version };
    this.onmessage?.({ data: JSON.stringify({ type: "state", state }) });
  }
  seen(): string[] {
    return this.sent.filter((m) => m.includes('"seen"'));
  }
}

describe("Live", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", FakeSocket);
    vi.stubGlobal("requestAnimationFrame", (f: () => void) => setTimeout(f, 0));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("authenticates first, then asks only for the cameras a pane shows", () => {
    const live = new Live("ws://x/live", "tok", () => {});
    live.start();
    FakeSocket.last.open();
    expect(FakeSocket.last.sent).toEqual(['{"type":"auth","token":"tok"}', '{"type":"preview","cameras":[]}']);
    live.showCameras(["side"]);
    expect(FakeSocket.last.sent.at(-1)).toBe('{"type":"preview","cameras":["side"]}');
  });

  it("acks each new rep once, but not a rep already in a connection's first state", () => {
    const live = new Live("ws://x/live", "tok", () => {});
    live.start();
    const ws = FakeSocket.last;
    ws.open();
    ws.state(100.5); // counted before this page connected: no latency sample
    vi.advanceTimersByTime(10); // the zero-delay timers (a rep ack waits for a frame), not the heartbeat
    expect(ws.seen()).toEqual([]);
    ws.state(100.5);
    ws.state(103.25);
    ws.state(103.25);
    vi.advanceTimersByTime(10); // the zero-delay timers (a rep ack waits for a frame), not the heartbeat
    expect(ws.seen()).toEqual(['{"type":"seen","t":103.25}']);
  });

  it("reconnects with backoff, and a rep it missed meanwhile is not acked late", () => {
    const live = new Live("ws://x/live", "tok", () => {});
    live.start();
    const first = FakeSocket.last;
    first.open();
    first.state(1);
    first.onclose?.({ code: 1006 });
    expect(live.connected).toBe(false);
    vi.advanceTimersByTime(500);
    const second = FakeSocket.last;
    expect(second).not.toBe(first);
    second.open();
    second.state(2);
    vi.advanceTimersByTime(10); // the zero-delay timers (a rep ack waits for a frame), not the heartbeat
    expect(second.seen()).toEqual([]);
  });

  it("gives up on a refused token instead of retrying", () => {
    const refused = vi.fn();
    const live = new Live("ws://x/live", "tok", refused);
    live.start();
    const ws = FakeSocket.last;
    ws.onclose?.({ code: 4401 });
    vi.advanceTimersByTime(10); // the zero-delay timers (a rep ack waits for a frame), not the heartbeat
    expect(refused).toHaveBeenCalledOnce();
    expect(FakeSocket.last).toBe(ws);
  });

  it("pings every 15 s, and core's answers keep the connection", () => {
    const live = new Live("ws://x/live", "tok", () => {});
    live.start();
    const ws = FakeSocket.last;
    ws.open();
    for (let i = 0; i < 8; i++) {
      vi.advanceTimersByTime(PING_EVERY_MS);
      ws.onmessage?.({ data: '{"type":"pong"}' });
    }
    expect(ws.sent.filter((m) => m === '{"type":"ping"}').length).toBe(8);
    expect(FakeSocket.last).toBe(ws);
    expect(live.connected).toBe(true);
  });

  it("treats 35 s without a message as a dead connection: drops the frozen preview and reconnects", () => {
    const live = new Live("ws://x/live", "tok", () => {});
    live.start();
    const ws = FakeSocket.last;
    ws.open();
    live.showCameras(["side"]);
    ws.onmessage?.({ data: new Uint8Array([0x01, 0xff, 0xd8]).buffer });
    expect(live.previews.side).toBeDefined();
    vi.advanceTimersByTime(DEAD_AFTER_MS - 5000);
    expect(live.connected).toBe(true);
    vi.advanceTimersByTime(5000);
    expect(live.connected).toBe(false);
    expect(live.previews.side).toBeUndefined();
    expect(ws.closed).toBe(true);
    vi.advanceTimersByTime(500); // the first backoff step
    expect(FakeSocket.last).not.toBe(ws);
    FakeSocket.last.open();
    expect(live.connected).toBe(true);
    ws.onclose?.({ code: 1006 }); // the dead socket closing late changes nothing
    expect(live.connected).toBe(true);
  });

  it("stops pinging once stopped", () => {
    const live = new Live("ws://x/live", "tok", () => {});
    live.start();
    const ws = FakeSocket.last;
    ws.open();
    live.stop();
    const sent = ws.sent.length;
    vi.advanceTimersByTime(DEAD_AFTER_MS * 3);
    expect(ws.sent.length).toBe(sent);
    expect(FakeSocket.last).toBe(ws);
  });
});
