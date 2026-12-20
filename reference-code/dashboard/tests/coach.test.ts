import { describe, expect, it } from "vitest";
import { coachPanel, lastSetCard } from "../src/lib/coach";
import type { CheckSummary, LastSetView, LiveState, SetView } from "../src/lib/types";

const NOW = Date.parse("2027-01-15T08:10:00Z");
const CUES = ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back", "1 s up, squeeze, 2 s down"];
const LOWERING: CheckSummary = {
  key: "lowering",
  label: "Lowering",
  unit: "s",
  digits: 1,
  value: 0.8,
  aim: { min: 1.5 },
  missed: 13,
  measured: 13,
  worst: { rep: 9, value: 0.5 },
};
const RISE: CheckSummary = {
  key: "torso_rise",
  label: "Torso rise",
  unit: "°",
  digits: 0,
  value: 12,
  aim: { max: 6 },
  missed: 11,
  measured: 13,
  worst: { rep: 12, value: 19 },
};
const LAST: LastSetView = {
  position: 3,
  weight_kg: 35,
  reps: 13,
  reps_by_side: { left: 6, right: 7 },
  checks: [LOWERING, RISE],
  good: false,
  headline: "Lowered too fast on all 13 reps. Torso lifted on 11.",
};

function openSet(over: Partial<SetView> = {}): SetView {
  return {
    id: "s4",
    position: 4,
    weight_kg: 35,
    weight_source: "auto",
    reps: 5,
    partial_reps: 0,
    reps_by_side: { left: 2, right: 3 },
    started_at: "2027-01-15T08:09:00Z",
    ended_at: null,
    open: true,
    ...over,
  };
}

function view(over: Partial<LiveState> = {}): LiveState {
  return {
    state: "active",
    exercise: { slug: "dumbbell_row", name: "Dumbbell row", category: "dumbbell", views: "3d", per_side: true },
    sets: [],
    next: { position: 4, weight_kg: 35, weight_source: "auto" },
    rest_since: "2027-01-15T08:08:30Z",
    coaching: { cues: CUES, targets: {} },
    last_set: LAST,
    ...over,
  } as unknown as LiveState;
}

describe("coachPanel", () => {
  it("shows the cues and the last set between sets", () => {
    const panel = coachPanel(view(), NOW);
    expect(panel.kind).toBe("cards");
    if (panel.kind !== "cards") return;
    expect(panel.exercise).toBe("Dumbbell row");
    expect(panel.cues).toEqual(CUES);
    expect(panel.last?.title).toBe("Last set · set 3 · 35 kg");
  });

  it("leaves out a card with nothing to show", () => {
    const noCues = coachPanel(view({ coaching: { cues: [], targets: {} } }), NOW);
    expect(noCues.kind === "cards" && noCues.cues).toEqual([]);
    expect(noCues.kind === "cards" && noCues.last !== null).toBe(true);
    const noLast = coachPanel(view({ last_set: null }), NOW);
    expect(noLast.kind === "cards" && noLast.last).toBeNull();
  });

  it("shows the rest timer large with neither card, or the next set before the first", () => {
    expect(coachPanel(view({ coaching: null, last_set: null }), NOW)).toEqual({ kind: "rest", text: "1:30" });
    const fresh = view({ coaching: null, last_set: null, rest_since: null });
    expect(coachPanel(fresh, NOW)).toEqual({ kind: "next", text: "Set 4 · 35 kg" });
  });

  it("works with a core from before form feedback (no coaching or last_set at all)", () => {
    const old = view();
    delete old.coaching;
    delete old.last_set;
    expect(coachPanel(old, NOW).kind).toBe("rest");
  });

  it("shows a huge counter and the first two cues during a set", () => {
    const panel = coachPanel(view({ state: "set", sets: [openSet()], last_set: null, rest_since: null }), NOW);
    expect(panel).toEqual({
      kind: "counting",
      label: "Set 4 · 35 kg",
      reps: 5,
      bySide: { left: 2, right: 3 },
      partial: 0,
      strip: CUES.slice(0, 2),
    });
    const plain = coachPanel(view({ state: "set", sets: [openSet({ reps_by_side: null })], coaching: null }), NOW);
    expect(plain.kind === "counting" && plain.strip).toEqual([]);
  });

  it("times a manual set instead of counting reps", () => {
    const walk = view({
      state: "set",
      exercise: {
        slug: "farmers_walk",
        name: "Farmer's walk",
        category: "dumbbell",
        views: null,
        per_side: false,
        measure: "distance",
        manual: true,
        block_id: "b3",
      },
      sets: [openSet({ position: 2, reps: 0, reps_by_side: null, started_at: "2027-01-15T08:09:18Z" })],
      coaching: null,
      last_set: null,
      rest_since: null,
    });
    expect(coachPanel(walk, NOW)).toEqual({ kind: "timing", label: "Farmer's walk · set 2", timer: "0:42" });
  });
});

describe("lastSetCard", () => {
  it("has the headline, the reps per side and one tile per check, in core's order", () => {
    const card = lastSetCard(LAST);
    expect(card.reps).toBe("L 6 · R 7");
    expect(card.headline).toBe(LAST.headline);
    expect(card.good).toBe(false);
    expect(card.tiles).toEqual([
      {
        key: "lowering",
        label: "Lowering",
        value: "0.8 s",
        aim: "aim 1.5 s or more",
        missedRep: "rep 9: 0.5 s · 13 missed",
        tone: "warn",
      },
      {
        key: "torso_rise",
        label: "Torso rise",
        value: "12°",
        aim: "aim 6° or less",
        missedRep: "rep 12: 19° · 11 missed",
        tone: "warn",
      },
    ]);
  });

  it("draws any check core sends, with no check named in its code", () => {
    const lean = {
      key: "lean_back",
      label: "Lean back",
      unit: "°",
      digits: 0,
      value: 9,
      aim: { max: 10 },
      missed: 0,
      measured: 8,
      worst: null,
    };
    const worst = { rep: 4, value: 0.5 };
    const lowering = { ...LOWERING, digits: 2, value: 0.1, aim: { min: 1 }, missed: 2, measured: 6, worst };
    const card = lastSetCard({ ...LAST, checks: [lean, lowering] });
    expect(card.tiles).toEqual([
      { key: "lean_back", label: "Lean back", value: "9°", aim: "aim 10° or less", missedRep: null, tone: "good" },
      {
        key: "lowering",
        label: "Lowering",
        value: "0.10 s",
        aim: "aim 1 s or more",
        missedRep: "rep 4: 0.50 s · 2 missed",
        tone: "warn",
      },
    ]);
  });

  it("names the worst missed rep, as the median can meet the aim while a rep missed it", () => {
    // A squat set: median 1.0 s against an aim of 0.8 s or more, but rep 1 took 0.6 s.
    const descent = { ...LOWERING, label: "Descent", value: 1, aim: { min: 0.8 }, missed: 1, measured: 5 };
    const card = lastSetCard({ ...LAST, checks: [{ ...descent, worst: { rep: 1, value: 0.6 } }] });
    expect(card.tiles.map((t) => [t.value, t.aim, t.missedRep, t.tone])).toEqual([
      ["1.0 s", "aim 0.8 s or more", "rep 1: 0.6 s", "warn"],
    ]);
  });

  it("names no rep on a green tile, or for a miss from a core that sends no worst rep", () => {
    const old = { ...RISE } as Partial<CheckSummary>;
    delete old.worst; // a core before 2026-11-28
    const card = lastSetCard({ ...LAST, checks: [{ ...LOWERING, missed: 0, worst: null }, old as CheckSummary] });
    expect(card.tiles.map((t) => [t.tone, t.missedRep])).toEqual([["good", null], ["warn", null]]);
  });

  it("dims a check with no reading and colours from the counts, not the median", () => {
    const none = { ...LOWERING, value: null, missed: 0, measured: 0 };
    const card = lastSetCard({ ...LAST, checks: [none, { ...RISE, value: 6, missed: 1 }] });
    expect(card.tiles.map((t) => [t.value, t.tone])).toEqual([["—", "none"], ["6°", "warn"]]);
  });

  it("puts back the decimals JSON drops from a whole number", () => {
    const card = lastSetCard({ ...LAST, checks: [{ ...LOWERING, value: 2 }, { ...RISE, value: 3 }] });
    expect(card.tiles.map((t) => t.value)).toEqual(["2.0 s", "3°"]);
  });

  it("shows a negative number and an odd float at core's digits", () => {
    const card = lastSetCard({ ...LAST, checks: [{ ...LOWERING, value: 0.30000000000000004 }, { ...RISE, value: -2 }] });
    expect(card.tiles.map((t) => t.value)).toEqual(["0.3 s", "-2°"]);
  });

  it("leaves the aim empty when the check has neither bound", () => {
    expect(lastSetCard({ ...LAST, checks: [{ ...LOWERING, aim: {} }] }).tiles[0].aim).toBe("");
  });

  it("has no tiles from a core before form checks (no checks list)", () => {
    const old = { ...LAST, checks: undefined } as unknown as LastSetView;
    expect(lastSetCard(old).tiles).toEqual([]);
  });

  it("names a set of one rep and a weight not known", () => {
    const card = lastSetCard({ ...LAST, reps: 1, reps_by_side: null, weight_kg: null });
    expect(card.reps).toBe("1 rep");
    expect(card.title).toBe("Last set · set 3 · — kg");
  });
});
