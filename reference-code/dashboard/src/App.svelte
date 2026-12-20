<script lang="ts">
  import Dashboard from "./Dashboard.svelte";
  import { Api } from "./lib/api";
  import { Live } from "./lib/live.svelte";
  import { liveUrl } from "./lib/protocol";
  import { clearToken, retryUrl, safeStorage, takeToken } from "./lib/token";

  const store = safeStorage();
  const found = takeToken(location.hash, store);
  if (found.hash !== location.hash) history.replaceState(null, "", location.pathname + location.search + found.hash);

  let refused = $state(false);
  const token = found.token;
  const live = token
    ? new Live(liveUrl(location), token, () => {
        clearToken(store);
        refused = true;
      })
    : null;
  const api = token ? new Api(token) : null;

  // a fragment-only navigation would not reload: put the token back in the URL, then reload
  function retry(): void {
    history.replaceState(null, "", retryUrl(location, token));
    location.reload();
  }
</script>

{#if refused}
  <!-- the wall screen has only a mouse: a way back that needs no keyboard -->
  <main class="center setup">
    <h1>Gym dashboard</h1>
    <p class="huge">Core refused this screen's token</p>
    <button class="big huge primary" onclick={retry}>Retry</button>
    <p class="dim fine">
      If Retry lands here again, the token changed on the box. Over ssh, copy <code>GYM_API_TOKEN</code> from the box's
      <code>deploy/.env</code> into the Pi's <code>/etc/gym-app/kiosk.env</code> through a pipe, then
      <code>sudo systemctl restart gym-kiosk</code> (pi/README.md).
    </p>
  </main>
{:else if live === null || api === null}
  <main class="center setup">
    <h1>Gym dashboard</h1>
    <p>This screen has no API token.</p>
    <p class="dim">Open it as <code>http://BOX_IP:8090/#token=…</code> (see deploy/README.md).</p>
  </main>
{:else}
  <Dashboard {live} {api} />
{/if}
