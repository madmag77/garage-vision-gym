// "Click/Tap again to confirm" (user decision B), without the DOM: ConfirmButton.svelte keeps the 3 s disarm timer.

/** A second click sooner than this after arming is the tail of a double-click, not a confirmation. */
export const CONFIRM_AFTER_MS = 400;

export class Confirm {
  private armedAt: number | null = null;

  get armed(): boolean {
    return this.armedAt !== null;
  }

  /** A click at `now` (ms): arms, confirms (and disarms), or is ignored as part of a double-click. */
  click(now: number): "armed" | "confirmed" | "ignored" {
    if (this.armedAt === null) {
      this.armedAt = now;
      return "armed";
    }
    if (now - this.armedAt < CONFIRM_AFTER_MS) return "ignored";
    this.armedAt = null;
    return "confirmed";
  }

  disarm(): void {
    this.armedAt = null;
  }
}
