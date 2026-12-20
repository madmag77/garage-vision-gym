import { describe, expect, it } from "vitest";
import { clearToken, retryUrl, takeToken, TOKEN_KEY } from "../src/lib/token";

function memory(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (k: string) => data.get(k) ?? null,
    key: (i: number) => [...data.keys()][i] ?? null,
    removeItem: (k: string) => void data.delete(k),
    setItem: (k: string, v: string) => void data.set(k, v),
  };
}

describe("token", () => {
  it("takes the token from the URL fragment, keeps it and removes it from the fragment", () => {
    const store = memory();
    expect(takeToken("#token=abc", store)).toEqual({ token: "abc", hash: "" });
    expect(store.getItem(TOKEN_KEY)).toBe("abc");
    expect(takeToken("#token=x&cam=front", null)).toEqual({ token: "x", hash: "#cam=front" });
  });

  it("falls back to the kept token", () => {
    const store = memory();
    store.setItem(TOKEN_KEY, "kept");
    expect(takeToken("", store)).toEqual({ token: "kept", hash: "" });
    clearToken(store);
    expect(takeToken("", store)).toEqual({ token: null, hash: "" });
    expect(takeToken("", null)).toEqual({ token: null, hash: "" });
  });

  it("retries a refused token by reloading with it in the fragment again", () => {
    const loc = { pathname: "/", search: "" };
    expect(retryUrl(loc, "abc123")).toBe("/#token=abc123");
    expect(retryUrl({ pathname: "/x", search: "?a=1" }, "t o")).toBe("/x?a=1#token=t+o");
    expect(retryUrl(loc, null)).toBe("/");
  });
});
