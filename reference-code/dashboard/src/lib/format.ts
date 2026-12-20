import type { Camera } from "./protocol";
import type {
  CameraStatus,
  Exercise,
  HeartRate,
  LiveState,
  Measure,
  SetView,
  Sides,
} from "./types";

export function duration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

export function kg(weight: number | null): string {
  return weight === null ? "— kg" : `${Number(weight.toFixed(2))} kg`;
}

/** Total reps, or "L n / R n" for a per-side set (any exercise with `sides: each`). */
export function repsText(reps: number, bySide: Sides | null): string {
  return bySide ? `L ${bySide.left} / R ${bySide.right}` : String(reps);
}

export function secondsSince(iso: string | null, nowMs: number): number | null {
  return iso === null ? null : (nowMs - Date.parse(iso)) / 1000;
}

export const HEART_RATE_FRESH_S = 30;

/** "♥ 128" while core's newest heart-rate reading is at most 30 s old on core's clock (`nowMs`), else null: a Watch
 * that stopped sending leaves no stale number. */
export function heartRateText(
  hr: HeartRate | null | undefined,
  nowMs: number,
): string | null {
  if (!hr) return null;
  const age = secondsSince(hr.at, nowMs);
  return age !== null && age <= HEART_RATE_FRESH_S ? `♥ ${hr.bpm}` : null;
}

/** A set's "142/158" (average/max) for the set table's ♥ column; "" without them. */
export function setHeartRate(set: Pick<SetView, "hr_avg" | "hr_max">): string {
  return set.hr_avg != null && set.hr_max != null
    ? `${set.hr_avg}/${set.hr_max}`
    : "";
}

/** The numbers of a set (today's, or last session's) that its text is made from. */
export interface SetNumbers {
  reps: number;
  reps_by_side: Sides | null;
  weight_kg: number | null;
  distance_m?: number | null;
  duration_s?: number | null;
}

const UNITS: Record<Measure, string> = {
  reps: "reps",
  distance: "m",
  time: "s",
};

/** 1.5 -> "1.5", 40 -> "40". */
function num(value: number): string {
  return String(Number(value.toFixed(2)));
}

/** " · m" after a manual exercise's name in a picker ("Farmer's walk · m"); nothing for a counted one. */
export function measureSuffix(ex: Exercise): string {
  return ex.manual ? ` · ${UNITS[ex.measure ?? "reps"]}` : "";
}

/** A set's row text. A counted exercise's as before ("100 kg × 8"); a manual one's by its measure, then its weight
 * (the iPhone's SetText): "40 m · 60 kg", "45 s", "8 reps · +10 kg" (a bodyweight exercise's weight is added). */
export function setText(
  set: SetNumbers,
  ex: Pick<Exercise, "category" | "measure" | "manual"> | null,
): string {
  if (!ex?.manual)
    return `${kg(set.weight_kg)} × ${repsText(set.reps, set.reps_by_side)}`;
  const measure = ex.measure ?? "reps";
  const number =
    measure === "distance"
      ? `${num(set.distance_m ?? 0)} m`
      : measure === "time"
        ? `${Math.round(set.duration_s ?? 0)} s`
        : set.reps_by_side
          ? repsText(set.reps, set.reps_by_side)
          : set.reps === 1
            ? "1 rep"
            : `${set.reps} reps`;
  const weight = set.weight_kg;
  if (weight === null || (ex.category === "bodyweight" && weight === 0))
    return number;
  return `${number} · ${ex.category === "bodyweight" ? "+" : ""}${num(weight)} kg`;
}

/** A set in the set table: a counted exercise's "70×5" ("14×L10/R10" per side; the weight in kg, "—" without
 * one), short enough that today, the heart rate and three past sessions fit the wall screen's right column on one
 * line each (the long "70 kg × 5" wrapped there, so fewer sets were in view). A manual set reads as setText. */
export function tableSetText(
  set: SetNumbers,
  ex: Pick<Exercise, "category" | "measure" | "manual"> | null,
): string {
  if (ex?.manual) return setText(set, ex);
  const weight = set.weight_kg === null ? "—" : num(set.weight_kg);
  const reps = set.reps_by_side
    ? `L${set.reps_by_side.left}/R${set.reps_by_side.right}`
    : String(set.reps);
  return `${weight}×${reps}`;
}

export interface ManualTimer {
  label: string; // "Farmer's walk · set 2"
  timer: string; // "0:42"
}

/** The manual set in progress (manual-exercises spec §2: "Farmer's walk · set 2 · 0:42 ● REC"): its label and
 * running time on core's clock; null without one. */
export function manualTimer(
  view: LiveState,
  nowMs: number,
): ManualTimer | null {
  const open = view.sets.find((s) => s.open);
  if (!view.exercise?.manual || !open) return null;
  return {
    label: `${view.exercise.name} · set ${open.position}`,
    timer: duration(secondsSince(open.started_at, nowMs) ?? 0),
  };
}

export const EMPTY_BAR_KG = 20;

/** The weight after pressing a ± button: quarter-kilo steps, 0-500 kg. An unknown weight starts at the empty bar
 * for a barbell lift (the exercise's `category` in exercises.yaml), else at the step's size (a dumbbell: 2.5 kg). */
export function stepWeight(
  current: number | null,
  step: number,
  category: string | undefined,
): number {
  if (current === null)
    return category === "barbell" ? EMPTY_BAR_KG : Math.abs(step);
  return Math.min(500, Math.max(0, Math.round((current + step) * 4) / 4));
}

/** A status-bar warning for a camera vision reports as not ok, e.g. "front camera: no frames". */
export function cameraProblem(
  name: string,
  camera: CameraStatus,
): string | null {
  return camera.status === "ok"
    ? null
    : `${name} camera: ${camera.status.replaceAll("_", " ")}`;
}

export interface CameraChip {
  camera: Camera;
  label: string; // the chip's name: "Side", "Front" (the problem, `detail`, follows it on a wide screen)
  text: string; // the full text: "side camera", or cameraProblem's "front camera: no frames"
  detail: string | null; // the problem alone ("no frames"), null when ok
  ok: boolean;
}

const CHIP_ORDER = ["side", "front"];

/** side and front first, then any other camera vision reports, in its order: none is dropped. */
function cameraNames(cameras: Record<string, CameraStatus>): string[] {
  const rest = Object.keys(cameras).filter(
    (name) => !CHIP_ORDER.includes(name),
  );
  return [...CHIP_ORDER.filter((name) => cameras[name]), ...rest];
}

/** The status bar's camera chips during a workout, while vision is connected (offline: the bar's own warning). */
export function cameraChips(view: LiveState | null): CameraChip[] {
  if (view === null || view.state === "idle" || !view.vision.connected)
    return [];
  return cameraNames(view.vision.cameras).map((name) => {
    const status = view.vision.cameras[name];
    const problem = cameraProblem(name, status);
    return {
      camera: name as Camera, // an unknown name still gets its chip
      label: `${name[0].toUpperCase()}${name.slice(1)}`,
      text: problem ?? `${name} camera`,
      detail: problem === null ? null : status.status.replaceAll("_", " "),
      ok: problem === null,
    };
  });
}

export interface PanelHead {
  state: string; // what the camera panel's head says: "working", the problem ("no frames") or "vision offline"
  ok: boolean;
  canSwitch: boolean; // the other camera is one vision reports
}

/** The camera panel's head for `camera`, with `other` the camera its switch button would show. */
export function panelHead(
  view: LiveState | null,
  camera: Camera,
  other: Camera,
): PanelHead {
  if (view === null || !view.vision.connected)
    return { state: "vision offline", ok: false, canSwitch: false };
  const status = view.vision.cameras[camera];
  const problem = status ? cameraProblem(camera, status) : null;
  return {
    state: !status
      ? "not reported"
      : problem === null
        ? "working"
        : status.status.replaceAll("_", " "),
    ok: problem === null && status !== undefined,
    canSwitch: other in view.vision.cameras,
  };
}

export const DB_OFFLINE = "Database offline — reps not being saved";
export const DB_REFUSED = "Database refused a save — reps not being saved";

/** The status bar's red alerts, shown whatever the screen: core can't save to Postgres (db_ok false: a save failed
 * and the workout can't be read back, or the save ending a timed-out session is refused; reps are not being
 * stored), saying whether the database is offline or
 * refused (db_problem; a core from before it sends none: offline), and vision's warning (e.g. its events are
 * refused). A core from before db_ok sends none: no alert. */
export function alerts(view: LiveState | null): string[] {
  if (view === null) return [];
  const out: string[] = [];
  if (view.db_ok === false)
    out.push(view.db_problem === "refused" ? DB_REFUSED : DB_OFFLINE);
  if (view.vision.warning) out.push(view.vision.warning);
  return out;
}

/** The set table's rows: today's set and each earlier session's set at that position (null where there is none), as
 * many rows as the longest of them, and at least up to the next set's. `past` is newest first: last time, then the
 * sessions before it. */
export function setRows<
  T extends { position: number },
  P extends { position: number },
>(
  today: T[],
  past: { sets: P[] }[],
  next: number | null = null, // the next set's position: its row is there even past every set so far
): { position: number; today: T | null; past: (P | null)[] }[] {
  const n = Math.max(today.length, ...past.map((p) => p.sets.length), next ?? 0);
  return Array.from({ length: n }, (_, i) => ({
    position: i + 1,
    today: today.find((s) => s.position === i + 1) ?? null,
    past: past.map((p) => p.sets.find((s) => s.position === i + 1) ?? null),
  }));
}

/** A past session's column heading: "8 Dec" (day first, in any locale: the column is narrow). */
export function pastDate(startedAt: string): string {
  const d = new Date(startedAt);
  return `${d.getDate()} ${d.toLocaleDateString("en-GB", { month: "short" })}`;
}
