// The workout screen's left section (layout A of the form-feedback spec): between sets the lifter's cues and the last
// set against its form checks; during a set a huge rep counter and the first two cues. Decided here so the tests cover
// it; CoachPanel.svelte only renders it.

import { duration, kg, manualTimer, secondsSince } from "./format";
import type { CheckSummary, LastSetView, LiveState, Sides } from "./types";

export interface Tile {
  key: string; // the check's key: what the tiles are told apart by
  label: string;
  value: string;
  aim: string;
  missedRep: string | null; // amber only: "rep 1: 0.6 s", "rep 3: 0.6 s · 2 missed" (the phone says the same)
  tone: "good" | "warn" | "none"; // green: no rep was flagged; amber: some rep was; dim: no reading
}

export interface LastSetCard {
  title: string; // "Last set · set 3 · 35 kg"
  reps: string; // "L 6 · R 7", "13 reps"
  headline: string;
  good: boolean;
  tiles: Tile[]; // one per form check core sends
}

export type Panel =
  | { kind: "counting"; label: string; reps: number; bySide: Sides | null; partial: number; strip: string[] }
  | { kind: "timing"; label: string; timer: string } // a manual set: nothing is counted, its clip is recording
  | { kind: "cards"; exercise: string; cues: string[]; last: LastSetCard | null }
  | { kind: "rest"; text: string }
  | { kind: "next"; text: string };

/** 1.5 -> "1.5", 2 -> "2": an aim as it reads on a tile, without trailing zeros. */
function num(value: number): string {
  return String(Number(value.toFixed(2)));
}

/** Core's number at the check's digits. Core already rounded it, so toFixed only puts back the ".0" JSON drops from a
 * whole number ("2.0 s") and cuts a float's noise (0.30000000000000004 -> "0.3"). */
function shown(value: number, digits: number): string {
  return value.toFixed(digits);
}

function withUnit(text: string, unit: string): string {
  return unit === "°" ? `${text}°` : `${text} ${unit}`;
}

/** The missed rep furthest from the aim, on an amber tile: the median can meet the aim while a rep missed it, so
 * this says which ("rep 1: 0.6 s"), with how many missed when more than one did. */
function missedRep(c: CheckSummary): string | null {
  const worst = c.worst;
  if (!worst || c.value === null || c.missed === 0) return null;
  const count = c.missed > 1 ? ` · ${c.missed} missed` : "";
  return `rep ${worst.rep}: ${withUnit(shown(worst.value, c.digits), c.unit)}${count}`;
}

/** One check's tile. The colour comes from the counts, not the median: with an even number of reps the rounded
 * median can land on the aim while some reps missed it. */
export function checkTile(c: CheckSummary): Tile {
  const atMost = c.aim.max !== undefined;
  const target = atMost ? c.aim.max : c.aim.min;
  return {
    key: c.key,
    label: c.label,
    value: c.value === null ? "—" : withUnit(shown(c.value, c.digits), c.unit),
    aim: target === undefined ? "" : `aim ${withUnit(num(target), c.unit)} or ${atMost ? "less" : "more"}`,
    missedRep: missedRep(c),
    tone: c.value === null ? "none" : c.missed > 0 ? "warn" : "good",
  };
}

export function lastSetCard(last: LastSetView): LastSetCard {
  const bySide = last.reps_by_side;
  return {
    title: `Last set · set ${last.position} · ${kg(last.weight_kg)}`,
    reps: bySide ? `L ${bySide.left} · R ${bySide.right}` : last.reps === 1 ? "1 rep" : `${last.reps} reps`,
    headline: last.headline,
    good: last.good,
    tiles: (last.checks ?? []).map(checkTile),
  };
}

/** What the left section shows. A card with nothing to show is left out; with neither card, the rest timer large (or
 * the next set's number and weight before the exercise's first set). */
export function coachPanel(view: LiveState, nowMs: number): Panel {
  const cues = view.coaching?.cues ?? [];
  const open = view.sets.find((s) => s.open);
  if (open) {
    const manual = manualTimer(view, nowMs);
    if (manual !== null) return { kind: "timing", ...manual };
    return {
      kind: "counting",
      label: `Set ${open.position} · ${kg(open.weight_kg)}`,
      reps: open.reps,
      bySide: open.reps_by_side,
      partial: open.partial_reps,
      strip: cues.slice(0, 2),
    };
  }
  const last = view.last_set ? lastSetCard(view.last_set) : null;
  if (cues.length > 0 || last !== null) return { kind: "cards", exercise: view.exercise?.name ?? "", cues, last };
  const rest = secondsSince(view.rest_since, nowMs);
  if (rest !== null) return { kind: "rest", text: duration(rest) };
  return { kind: "next", text: `Set ${view.next?.position ?? 1} · ${kg(view.next?.weight_kg ?? null)}` };
}
