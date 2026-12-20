import type { EndedState, Exercise, LiveState } from "./types";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** Core answers 503 when it did not apply the command, nor even try it: Postgres can't be reached
 * (service.Unavailable), or core can't save (service.NotApplied: it is dirty, or a timed-out session must end first).
 * The answer's db_problem says which, as the state's does: "offline" or "refused". */
export const DB_OFFLINE_NOTHING_CHANGED = "Database offline — nothing changed";
export const DB_NOT_SAVING_NOTHING_CHANGED = "Database not saving — nothing changed";

/** Commands to core (spec §9). Every call carries the bearer token; failures throw ApiError with core's detail (for
 * a 503, the plain DB_NOT_SAVING_NOTHING_CHANGED when its db_problem is "refused", else DB_OFFLINE_NOTHING_CHANGED,
 * in step with the status bar). */
export class Api {
  private token: string;

  constructor(token: string) {
    this.token = token;
  }

  private async call<T>(method: string, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = { Authorization: `Bearer ${this.token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let r: Response;
    try {
      r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch {
      throw new ApiError(0, "Core is not answering");
    }
    if (!r.ok) {
      let detail = `${r.status} ${r.statusText}`;
      let problem: unknown = null;
      try {
        const data = await r.json();
        if (typeof data?.detail === "string") detail = data.detail;
        problem = data?.db_problem;
      } catch {
        // not JSON
      }
      if (r.status === 503)
        throw new ApiError(503, problem === "refused" ? DB_NOT_SAVING_NOTHING_CHANGED : DB_OFFLINE_NOTHING_CHANGED);
      throw new ApiError(r.status, detail);
    }
    return (await r.json()) as T;
  }

  exercises = () => this.call<Exercise[]>("GET", "/exercises");
  startSession = () => this.call<LiveState>("POST", "/sessions");
  selectExercise = (slug: string) => this.call<LiveState>("POST", "/sessions/current/exercise", { slug });
  setWeight = (weightKg: number) =>
    this.call<LiveState>("POST", "/sessions/current/weight", { kg: weightKg, source: "dashboard" });
  endSet = () => this.call<LiveState>("POST", "/sessions/current/set/end");
  endSession = () => this.call<EndedState>("POST", "/sessions/current/end", { reason: "dashboard" });
}
