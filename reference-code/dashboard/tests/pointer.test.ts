import { describe, expect, it } from "vitest";
import { pointerVerb } from "../src/lib/pointer";

describe("pointerVerb", () => {
  it("says tap where nothing can hover (a phone)", () => {
    expect(pointerVerb((q) => ({ matches: q === "(hover: none)" }))).toBe("tap");
  });

  it("says click where a mouse can hover (the wall screen)", () => {
    expect(pointerVerb(() => ({ matches: false }))).toBe("click");
  });

  it("says click without matchMedia, or when it throws", () => {
    expect(pointerVerb(undefined)).toBe("click");
    expect(pointerVerb()).toBe("click"); // node: no window
    expect(
      pointerVerb(() => {
        throw new Error("no");
      }),
    ).toBe("click");
  });
});
