import { afterEach, describe, expect, it, vi } from "vitest";
import { Api, ApiError } from "../src/lib/api";

function answer(status: number, body: unknown): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })),
  );
}

async function failure(call: () => Promise<unknown>): Promise<ApiError> {
  try {
    await call();
  } catch (e) {
    return e as ApiError;
  }
  throw new Error("no error");
}

describe("Api", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("says plainly that nothing changed while the database is offline (503)", async () => {
    answer(503, { detail: "could not save the change, nothing was changed: ConnectionRefusedError(...)" });
    const err = await failure(() => new Api("t").setWeight(80));
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(503);
    expect(err.message).toBe("Database offline — nothing changed");
  });

  it("says the database is not saving when core answers 503 because it refused (the bar says refused too)", async () => {
    answer(503, {
      detail: "could not end the timed-out session first: ...; the database refused it: IntegrityError",
      db_problem: "refused",
    });
    const err = await failure(() => new Api("t").endSession());
    expect(err.status).toBe(503);
    expect(err.message).toBe("Database not saving — nothing changed");
  });

  it("says offline for a 503 that names no problem (or says offline)", async () => {
    answer(503, { detail: "nothing was changed; the database is unavailable", db_problem: "offline" });
    expect((await failure(() => new Api("t").endSet())).message).toBe("Database offline — nothing changed");
    vi.stubGlobal("fetch", vi.fn(async () => new Response("Service Unavailable", { status: 503 })));
    expect((await failure(() => new Api("t").endSet())).message).toBe("Database offline — nothing changed");
  });

  it("shows core's reason when the database refused a change (500): it is not offline", async () => {
    answer(500, { detail: "could not save the change, nothing was changed; the database refused it: IntegrityError" });
    const err = await failure(() => new Api("t").setWeight(80));
    expect(err.status).toBe(500);
    expect(err.message).toBe("could not save the change, nothing was changed; the database refused it: IntegrityError");
  });

  it("shows core's own detail for other refusals", async () => {
    answer(409, { detail: "no open set" });
    expect((await failure(() => new Api("t").endSet())).message).toBe("no open set");
  });

  it("says when core does not answer at all", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("network"))));
    expect((await failure(() => new Api("t").startSession())).message).toBe("Core is not answering");
  });
});
