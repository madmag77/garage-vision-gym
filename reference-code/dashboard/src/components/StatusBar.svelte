<script lang="ts">
  import { alerts, cameraChips, duration, secondsSince } from "../lib/format";
  import type { Camera } from "../lib/protocol";
  import type { LiveState } from "../lib/types";

  interface Props {
    view: LiveState | null;
    connected: boolean;
    now: number;
    open: Camera | null; // the camera whose panel is open
    onchip: (camera: Camera) => void;
  }
  let { view, connected, now, open, onchip }: Props = $props();

  const working = $derived(view !== null && view.state !== "idle");
  const elapsed = $derived(view?.session ? secondsSince(view.session.started_at, now) : null);
  const chips = $derived(cameraChips(view));
  const red = $derived(alerts(view));
  const notice = $derived.by(() => {
    const n = view?.notice;
    if (!n) return null;
    const age = secondsSince(n.at, now);
    return age !== null && age < 8 ? n.text : null;
  });
</script>

<header class="status">
  <span class="dot" class:ok={connected} title={connected ? "Connected to core" : "Not connected to core"}></span>
  {#each red as alert (alert)}<span class="alert" role="alert">{alert}</span>{/each}
  {#if !connected}<span class="warn">Reconnecting to core…</span>{/if}
  {#if working && view && !view.vision.connected}<span class="warn">Vision offline</span>{/if}
  {#each chips as chip (chip.camera)}
    <button
      class="chip"
      class:bad={!chip.ok}
      data-camera={chip.camera}
      aria-label="{chip.text}, show its picture"
      aria-pressed={open === chip.camera}
      onclick={() => onchip(chip.camera)}
    >
      {chip.label}{#if chip.detail}<span class="why">· {chip.detail}</span>{/if}
    </button>
  {/each}
  {#if notice}<span class="notice">{notice}</span>{/if}
  <span class="spacer"></span>
  {#if elapsed !== null}<span class="elapsed">{duration(elapsed)}</span>{/if}
</header>
