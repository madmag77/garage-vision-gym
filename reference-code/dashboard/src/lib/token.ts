// The API token reaches the kiosk in the URL fragment (http://BOX_IP:8090/#token=...), which browsers never send to
// the server; it is kept in localStorage so reloads work without it.

export const TOKEN_KEY = "gym-token";

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function safeStorage(): Store | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function takeToken(hash: string, store: Store | null): { token: string | null; hash: string } {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const fromHash = params.get("token");
  if (fromHash) {
    params.delete("token");
    try {
      store?.setItem(TOKEN_KEY, fromHash);
    } catch {
      // storage full or blocked: the token still works for this page load
    }
    const rest = params.toString();
    return { token: fromHash, hash: rest ? `#${rest}` : "" };
  }
  let kept: string | null = null;
  try {
    kept = store?.getItem(TOKEN_KEY) ?? null;
  } catch {
    kept = null;
  }
  return { token: kept, hash };
}

export function clearToken(store: Store | null): void {
  try {
    store?.removeItem(TOKEN_KEY);
  } catch {
    // nothing kept
  }
}

/** Where the "Retry" button on the refused-token screen goes: this page again, with the token this load started with
 * (the URL's, else the stored one) back in the fragment, so takeToken keeps it again. Without one, a plain reload. */
export function retryUrl(loc: { pathname: string; search: string }, token: string | null): string {
  const base = loc.pathname + loc.search;
  return token ? `${base}#${new URLSearchParams({ token })}` : base;
}
