// The live state core sends: gymcore Workout.view (core/src/gymcore/workout.py) + `vision` (VisionLink.status,
// vision_link.py) + `version`, `db_ok` and `db_problem` (Core.view, service.py). Keep in step with them.

export type WorkoutState = "idle" | "watching" | "active" | "set";

export interface Sides {
  left: number;
  right: number;
}

/** What a set's number is (exercises.yaml `measure`). */
export type Measure = "reps" | "distance" | "time";

/** GET /exercises, and the live state's `exercise` (ExerciseInfo.summary in exercises.py). */
export interface Exercise {
  slug: string;
  name: string;
  category: string; // barbell | dumbbell | bodyweight (no weight, or added weight: "+10 kg")
  views: string | null; // null for a manual exercise: no counter
  per_side: boolean; // `sides: each` in exercises.yaml: reps shown as "L n / R n"
  measure?: Measure; // absent from a core before manual exercises: reps
  manual?: boolean; // no counter: the lifter starts and ends the set and types its number in
}

export interface CurrentExercise extends Exercise {
  block_id: string;
}

export interface SetView {
  id: string;
  position: number; // the set's number within the day for this exercise (it counts across blocks)
  weight_kg: number | null;
  weight_source: string; // auto | dashboard | voice | watch | edit
  reps: number;
  partial_reps: number;
  reps_by_side: Sides | null;
  distance_m?: number | null; // a manual set's number when its exercise measures metres (reps is 0)
  duration_s?: number | null; // ... or seconds
  started_at: string | null;
  ended_at: string | null;
  open: boolean;
  // the heart rate when the set began, its average and maximum (workout.set_heart_rate); null without the Watch's
  // readings, absent from a core before heart rate
  hr_start?: number | null;
  hr_avg?: number | null;
  hr_max?: number | null;
}

export interface NextSet {
  position: number;
  weight_kg: number | null;
  weight_source: string;
}

export interface PastSet {
  position: number;
  weight_kg: number | null;
  reps: number;
  reps_by_side: Sides | null;
  distance_m?: number | null;
  duration_s?: number | null;
}

export interface LastSession {
  started_at: string;
  sets: PastSet[];
}

export interface CameraStatus {
  status: string; // vision's: ok | starting | no_frames | error
  message: string;
}

export interface VisionStatus {
  connected: boolean;
  mode: string | null; // null while vision is unreachable (VisionLink.status); nothing here reads it
  exercise: string | null; // likewise
  cameras: Record<string, CameraStatus>; // {} once vision is lost
  // e.g. core refuses vision's events (token mismatch), or vision dropped events core refused (for 10 minutes after
  // the last): shown in red, always
  warning: string | null;
}

/** The current exercise's cues and targets (Workout.view's `coaching`). */
export interface CoachingView {
  cues: string[]; // 0-4, each 1-60 characters
  targets: Record<string, number>; // check name -> the number that replaces its aim
}

/** One form check of the last set (coaching.last_set_summary): the median over its full reps, as core rounded it. */
export interface CheckSummary {
  key: string;
  label: string;
  unit: string; // "s" | "°"
  digits: number; // decimals core rounded to
  value: number | null; // null: no rep was measured
  aim: { max?: number; min?: number }; // exactly one: at most / at least
  missed: number; // full reps that missed the aim
  measured: number; // full reps with a value
  // The missed rep furthest from the aim: its 1-based place among the set's full reps and its value at `digits`.
  // null when nothing missed; absent from a core before 2026-11-28.
  worst?: { rep: number; value: number } | null;
}

/** The last closed set of this exercise against its form checks (coaching.last_set_summary). */
export interface LastSetView {
  position: number;
  weight_kg: number | null;
  reps: number;
  reps_by_side: Sides | null;
  checks: CheckSummary[];
  good: boolean; // nothing flagged and something measured: the headline is green
  headline: string; // e.g. "Lowered too fast on all 13 reps. Torso lifted on 11."
}

/** The Watch's newest heart-rate reading (Workout.view's heart_rate). */
export interface HeartRate {
  bpm: number;
  at: string; // the reading's time; hidden once it is 30 s before core's clock
}

export interface LiveState {
  state: WorkoutState;
  server_time: string;
  session: { id: string; started_at: string } | null;
  exercise: CurrentExercise | null;
  sets: SetView[]; // today's sets of the current exercise, every block, the open one last
  next: NextSet | null; // only while an exercise is chosen and no set is open
  last_session: LastSession | null;
  earlier_sessions?: LastSession[]; // the (up to) two sessions with the exercise before last_session's, newest first
  rest_since: string | null; // null while a set is open
  last_rep_t: number | null; // the last counted rep's capture time (vision's clock, Unix seconds)
  notice: { text: string; at: string } | null; // e.g. "Not counted: <reason>" for a rejected rep
  vision: VisionStatus;
  version: string;
  // false while core can't save: a save failed and reading the workout back from Postgres failed too (Core.dirty),
  // or Postgres refuses the save that ends a timed-out session (Core.end_refused). Nothing (reps, weights) is stored
  // and core answers 503 (NotApplied) to every command until it can save again. db_problem says why
  db_ok: boolean;
  // while db_ok is false: "offline" (Postgres can't be reached) or "refused" (Postgres is up but refused the reload,
  // or the timed-out session's end); core's 503 carries the same db_problem (Api's message). null otherwise. Absent
  // from a core before it
  db_problem?: "offline" | "refused" | null;
  // form feedback: absent from a core before it, null without coaching for the exercise (or with no set closed in
  // this block yet, or while a set is open, for last_set)
  coaching?: CoachingView | null;
  last_set?: LastSetView | null;
  heart_rate?: HeartRate | null; // null until the session's first reading; absent from a core before heart rate
}

/** POST /sessions/current/end answers with the idle state plus the session that ended. */
export interface EndedState extends LiveState {
  ended_session: { id: string; started_at: string | null; ended_at: string | null; ended_reason: string };
}
