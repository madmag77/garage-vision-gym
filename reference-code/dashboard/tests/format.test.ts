import { describe, expect, it } from "vitest";
import {
  alerts,
  setRows,
  cameraChips,
  cameraProblem,
  panelHead,
  duration,
  kg,
  repsText,
  secondsSince,
  stepWeight,
  manualTimer,
  measureSuffix,
  setText,
  heartRateText,
  setHeartRate,
  tableSetText,
  pastDate,
} from "../src/lib/format";
import type { SetNumbers } from "../src/lib/format";
import type { LiveState } from "../src/lib/types";

describe("format", () => {
  it("shows the heart rate only while it is at most 30 s old on core's clock", () => {
    const at = "2027-01-15T08:00:00.000Z";
    expect(heartRateText({ bpm: 128, at }, Date.parse(at) + 30_000)).toBe(
      "♥ 128",
    );
    expect(heartRateText({ bpm: 128, at }, Date.parse(at) + 30_500)).toBeNull();
    expect(heartRateText(null, Date.parse(at))).toBeNull();
    expect(heartRateText(undefined, Date.parse(at))).toBeNull(); // a core before heart rate
  });

  it("writes a set's heart rate as average / max, empty without it", () => {
    expect(setHeartRate({ hr_avg: 142, hr_max: 158 })).toBe("142/158");
    expect(setHeartRate({ hr_avg: null, hr_max: null })).toBe("");
    expect(setHeartRate({})).toBe(""); // a core before heart rate
  });

  it("formats durations like a stopwatch", () => {
    expect(duration(7)).toBe("0:07");
    expect(duration(725.9)).toBe("12:05");
    expect(duration(3723)).toBe("1:02:03");
    expect(duration(-3)).toBe("0:00");
  });

  it("formats weights", () => {
    expect(kg(100)).toBe("100 kg");
    expect(kg(102.5)).toBe("102.5 kg");
    expect(kg(null)).toBe("— kg");
  });

  it("shows per-side reps as L n / R n for any per-side exercise", () => {
    expect(repsText(5, null)).toBe("5");
    expect(repsText(6, { left: 3, right: 3 })).toBe("L 3 / R 3");
    expect(repsText(4, { left: 4, right: 0 })).toBe("L 4 / R 0");
  });

  it("measures time since an ISO instant", () => {
    const at = "2027-01-15T08:00:00.000Z";
    expect(secondsSince(at, Date.parse(at) + 65_400)).toBe(65.4);
    expect(secondsSince(null, 0)).toBeNull();
  });

  it("steps weights within 0-500 kg", () => {
    expect(stepWeight(100, 2.5, "barbell")).toBe(102.5);
    expect(stepWeight(60, -1, "barbell")).toBe(59);
    expect(stepWeight(1, -2.5, "dumbbell")).toBe(0);
    expect(stepWeight(499, 2.5, "barbell")).toBe(500);
  });

  it("starts an unknown weight from the empty bar for a barbell lift, else from the step", () => {
    expect(stepWeight(null, 1, "barbell")).toBe(20);
    expect(stepWeight(null, -2.5, "barbell")).toBe(20);
    expect(stepWeight(null, 2.5, "dumbbell")).toBe(2.5);
    expect(stepWeight(null, -2.5, "dumbbell")).toBe(2.5);
    expect(stepWeight(null, 1, "dumbbell")).toBe(1);
    expect(stepWeight(null, 1, "")).toBe(1); // no category in the catalogue: nothing to assume
    expect(stepWeight(null, 1, undefined)).toBe(1);
  });

  it("names a camera problem from vision's status (ok is no problem)", () => {
    expect(cameraProblem("side", { status: "ok", message: "" })).toBeNull();
    expect(
      cameraProblem("front", {
        status: "no_frames",
        message: "waiting for frames",
      }),
    ).toBe("front camera: no frames");
    expect(
      cameraProblem("side", { status: "some_new_status", message: "" }),
    ).toBe("side camera: some new status");
  });

  it("raises a red alert while core can't save to the database, and for vision's warning", () => {
    const view = (dbOk: boolean | undefined, warning: string | null = null) =>
      ({ db_ok: dbOk, vision: { warning } }) as unknown as LiveState;
    expect(alerts(view(true))).toEqual([]);
    expect(alerts(view(undefined))).toEqual([]); // a core from before db_ok
    expect(alerts(null)).toEqual([]);
    expect(alerts(view(false))).toEqual([
      "Database offline — reps not being saved",
    ]);
    expect(alerts(view(false, "vision's events are refused"))).toEqual([
      "Database offline — reps not being saved",
      "vision's events are refused",
    ]);
  });

  it("says whether the database is offline or refused the save (db_problem)", () => {
    const view = (dbOk: boolean, problem: string | null | undefined) =>
      ({
        db_ok: dbOk,
        db_problem: problem,
        vision: { warning: null },
      }) as unknown as LiveState;
    expect(alerts(view(false, "offline"))).toEqual([
      "Database offline — reps not being saved",
    ]);
    expect(alerts(view(false, "refused"))).toEqual([
      "Database refused a save — reps not being saved",
    ]);
    // a core from before db_problem: offline, as it always said
    expect(alerts(view(false, undefined))).toEqual([
      "Database offline — reps not being saved",
    ]);
    expect(alerts(view(true, null))).toEqual([]);
  });

  it("makes one chip per camera, side first, with the problem's text when it is not ok", () => {
    const view = (
      state: string,
      connected: boolean,
      cameras: Record<string, string>,
    ) =>
      ({
        state,
        vision: {
          connected,
          cameras: Object.fromEntries(
            Object.entries(cameras).map(([n, s]) => [
              n,
              { status: s, message: "" },
            ]),
          ),
        },
      }) as unknown as LiveState;
    expect(
      cameraChips(view("active", true, { front: "no_frames", side: "ok" })),
    ).toEqual([
      {
        camera: "side",
        label: "Side",
        text: "side camera",
        detail: null,
        ok: true,
      },
      {
        camera: "front",
        label: "Front",
        text: "front camera: no frames",
        detail: "no frames",
        ok: false,
      },
    ]);
    // a camera with another name still gets its chip, after side and front
    expect(
      cameraChips(
        view("active", true, { rear: "ok", front: "ok", side: "ok" }),
      ).map((c) => c.camera),
    ).toEqual(["side", "front", "rear"]);
    expect(
      cameraChips(view("active", true, { side: "ok" })).map((c) => c.camera),
    ).toEqual(["side"]);
    expect(cameraChips(view("idle", true, { side: "ok" }))).toEqual([]); // no workout: no chips
    expect(cameraChips(view("active", false, {}))).toEqual([]); // vision offline: its own warning
    expect(cameraChips(null)).toEqual([]);
  });

  it("describes the camera panel's head: the problem alone, vision offline, a switch only to a reported camera", () => {
    const view = (connected: boolean, cameras: Record<string, string>) =>
      ({
        state: "active",
        vision: {
          connected,
          cameras: Object.fromEntries(
            Object.entries(cameras).map(([n, s]) => [
              n,
              { status: s, message: "" },
            ]),
          ),
        },
      }) as unknown as LiveState;
    expect(
      panelHead(
        view(true, { side: "ok", front: "no_frames" }),
        "front",
        "side",
      ),
    ).toEqual({
      state: "no frames",
      ok: false,
      canSwitch: true,
    });
    expect(
      panelHead(view(true, { side: "ok", front: "ok" }), "side", "front"),
    ).toEqual({
      state: "working",
      ok: true,
      canSwitch: true,
    });
    expect(
      panelHead(view(true, { side: "ok" }), "side", "front").canSwitch,
    ).toBe(false);
    expect(
      panelHead(view(false, { side: "ok", front: "ok" }), "side", "front"),
    ).toEqual({
      state: "vision offline",
      ok: false,
      canSwitch: false,
    });
    expect(panelHead(null, "side", "front").state).toBe("vision offline");
  });
});

describe("manual exercises", () => {
  const walk = {
    category: "dumbbell",
    measure: "distance",
    manual: true,
  } as const;
  const plank = {
    category: "bodyweight",
    measure: "time",
    manual: true,
  } as const;
  const pullup = {
    category: "bodyweight",
    measure: "reps",
    manual: true,
  } as const;
  const set = (over: Partial<SetNumbers>): SetNumbers => ({
    reps: 0,
    reps_by_side: null,
    weight_kg: null,
    distance_m: null,
    duration_s: null,
    ...over,
  });

  it("writes a manual set by its measure, then its weight (added weight for bodyweight)", () => {
    expect(setText(set({ distance_m: 40, weight_kg: 60 }), walk)).toBe(
      "40 m · 60 kg",
    );
    expect(setText(set({ distance_m: 42.5 }), walk)).toBe("42.5 m");
    expect(setText(set({ duration_s: 45 }), plank)).toBe("45 s");
    expect(setText(set({ duration_s: 44.6 }), plank)).toBe("45 s");
    expect(setText(set({ reps: 8, weight_kg: 10 }), pullup)).toBe(
      "8 reps · +10 kg",
    );
    expect(setText(set({ reps: 1, weight_kg: 0 }), pullup)).toBe("1 rep");
  });

  it("writes a counted set as before", () => {
    const squat = {
      category: "barbell",
      measure: "reps",
      manual: false,
    } as const;
    expect(setText(set({ reps: 8, weight_kg: 100 }), squat)).toBe("100 kg × 8");
    expect(
      setText(
        set({ reps: 13, reps_by_side: { left: 6, right: 7 }, weight_kg: 35 }),
        null,
      ),
    ).toBe("35 kg × L 6 / R 7");
  });

  it("names a manual exercise's measure in the picker", () => {
    const ex = (measure: "reps" | "distance" | "time", manual: boolean) => ({
      slug: "x",
      name: "X",
      category: "bodyweight",
      views: null,
      per_side: false,
      measure,
      manual,
    });
    expect(measureSuffix(ex("distance", true))).toBe(" · m");
    expect(measureSuffix(ex("time", true))).toBe(" · s");
    expect(measureSuffix(ex("reps", true))).toBe(" · reps");
    expect(measureSuffix(ex("reps", false))).toBe("");
  });

  it("times the manual set in progress", () => {
    const view = {
      exercise: { name: "Farmer's walk", manual: true },
      sets: [
        { position: 1, open: false, started_at: "2027-01-15T08:05:00Z" },
        { position: 2, open: true, started_at: "2027-01-15T08:09:18Z" },
      ],
    } as unknown as LiveState;
    expect(manualTimer(view, Date.parse("2027-01-15T08:10:00Z"))).toEqual({
      label: "Farmer's walk · set 2",
      timer: "0:42",
    });
    expect(manualTimer({ ...view, sets: [] }, 0)).toBeNull();
    expect(
      manualTimer(
        {
          ...view,
          exercise: { name: "Squat", manual: false },
        } as unknown as LiveState,
        0,
      ),
    ).toBeNull();
  });
});

describe("setRows", () => {
  it("lines up today's sets with each earlier session's, as many rows as the longest", () => {
    const today = [{ position: 1, kg: 90 }];
    const past = [
      {
        sets: [
          { position: 1, kg: 90 },
          { position: 2, kg: 70 },
        ],
      },
      { sets: [] },
      { sets: [{ position: 1, kg: 80 }] },
    ];
    expect(setRows(today, past)).toEqual([
      {
        position: 1,
        today: { position: 1, kg: 90 },
        past: [{ position: 1, kg: 90 }, null, { position: 1, kg: 80 }],
      },
      { position: 2, today: null, past: [{ position: 2, kg: 70 }, null, null] },
    ]);
  });

  it("is empty with nothing today and nothing before", () => {
    expect(setRows([], [])).toEqual([]);
  });

  it("reaches the next set's row, past the sets done today and before", () => {
    const rows = setRows([{ position: 1 }], [{ sets: [{ position: 1 }] }], 2);
    expect(rows.map((r) => r.position)).toEqual([1, 2]);
    expect(rows[1]).toEqual({ position: 2, today: null, past: [null] });
    expect(setRows([], [], null)).toEqual([]);
  });
});

describe("set table text", () => {
  const set = (o: Partial<SetNumbers>): SetNumbers => ({ reps: 5, reps_by_side: null, weight_kg: 70, ...o });
  const squat = { category: "barbell", manual: false };

  it("writes a counted set short, so four sessions fit the wall screen's column without wrapping", () => {
    expect(tableSetText(set({}), squat)).toBe("70×5");
    expect(tableSetText(set({ weight_kg: 102.5, reps: 8 }), squat)).toBe("102.5×8");
    expect(tableSetText(set({ weight_kg: null }), squat)).toBe("—×5");
    expect(tableSetText(set({ weight_kg: 14, reps: 20, reps_by_side: { left: 10, right: 10 } }), squat)).toBe(
      "14×L10/R10",
    );
    expect(tableSetText(set({}), null)).toBe("70×5");
  });

  it("writes a manual set by its measure, as setText does", () => {
    const walk = { category: "barbell", measure: "distance" as const, manual: true };
    expect(tableSetText(set({ distance_m: 40, weight_kg: 60 }), walk)).toBe("40 m · 60 kg");
  });

  it("heads a past session's column with its day and month", () => {
    expect(pastDate("2026-12-10T11:50:00Z")).toMatch(/^10 Dec$/);
  });
});
