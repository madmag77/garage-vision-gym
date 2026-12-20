import { describe, expect, it } from "vitest";
import { CameraOverlay } from "../src/lib/overlay.svelte";
import type { Camera } from "../src/lib/protocol";

function overlay(): { o: CameraOverlay; asked: Camera[][] } {
  const asked: Camera[][] = [];
  return {
    o: new CameraOverlay({ showCameras: (cameras) => asked.push(cameras) }),
    asked,
  };
}

describe("CameraOverlay", () => {
  it("is closed and asks for no previews to begin with", () => {
    const { o, asked } = overlay();
    expect(o.camera).toBeNull();
    expect(asked).toEqual([]);
  });

  it("opens on a camera and asks core for that camera's previews only", () => {
    const { o, asked } = overlay();
    o.open("front");
    expect(o.camera).toBe("front");
    expect(o.other).toBe("side");
    expect(asked).toEqual([["front"]]);
  });

  it("switches to the other camera", () => {
    const { o, asked } = overlay();
    o.open("side");
    o.toggle();
    expect(o.camera).toBe("front");
    expect(asked).toEqual([["side"], ["front"]]);
  });

  it("closes and stops the previews, once", () => {
    const { o, asked } = overlay();
    o.open("side");
    o.close();
    o.close();
    expect(o.camera).toBeNull();
    expect(asked).toEqual([["side"], []]);
  });

  it("does nothing on a switch while closed", () => {
    const { o, asked } = overlay();
    o.toggle();
    expect(o.camera).toBeNull();
    expect(asked).toEqual([]);
  });
});
