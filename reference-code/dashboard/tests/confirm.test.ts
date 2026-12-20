import { describe, expect, it } from "vitest";
import { Confirm, CONFIRM_AFTER_MS } from "../src/lib/confirm";

describe("Confirm", () => {
  it("arms on the first click and acts on the next", () => {
    const c = new Confirm();
    expect(c.click(1000)).toBe("armed");
    expect(c.armed).toBe(true);
    expect(c.click(2500)).toBe("confirmed");
    expect(c.armed).toBe(false);
    expect(c.click(2600)).toBe("armed"); // a fresh start
  });

  it("ignores the second click of a double-click", () => {
    const c = new Confirm();
    expect(c.click(1000)).toBe("armed");
    expect(c.click(1000 + 120)).toBe("ignored");
    expect(c.click(1000 + CONFIRM_AFTER_MS - 1)).toBe("ignored");
    expect(c.armed).toBe(true);
    expect(c.click(1000 + CONFIRM_AFTER_MS)).toBe("confirmed");
  });

  it("starts over once disarmed", () => {
    const c = new Confirm();
    c.click(1000);
    c.disarm();
    expect(c.armed).toBe(false);
    expect(c.click(1500)).toBe("armed");
  });
});
