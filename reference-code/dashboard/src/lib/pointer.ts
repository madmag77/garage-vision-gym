// The wall screen is driven with a mouse, a phone with a finger: the hints name what the hand does there.

type Match = (query: string) => { matches: boolean };

const browserMatch: Match | undefined =
  typeof globalThis.matchMedia === "function" ? (query) => globalThis.matchMedia(query) : undefined;

/** "tap" where nothing can hover (a touch screen), else "click"; "click" too where matchMedia is missing or fails. */
export function pointerVerb(match: Match | undefined = browserMatch): "tap" | "click" {
  try {
    return match?.("(hover: none)").matches ? "tap" : "click";
  } catch {
    return "click";
  }
}
