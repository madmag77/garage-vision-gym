<script lang="ts">
  import { panelHead } from "../lib/format";
  import type { Live } from "../lib/live.svelte";
  import type { CameraOverlay } from "../lib/overlay.svelte";
  import type { LiveState } from "../lib/types";
  import PreviewPane from "./PreviewPane.svelte";

  interface Props {
    live: Live;
    view: LiveState | null;
    overlay: CameraOverlay;
  }
  let { live, view, overlay }: Props = $props();
  const camera = $derived(overlay.camera ?? "side");
  const head = $derived(panelHead(view, camera, overlay.other));
  const title = (name: string): string => `${name[0].toUpperCase()}${name.slice(1)} camera`;
</script>

<!-- a status-bar chip opens this in place of the workout screen, below the bar -->
<main class="camera-panel">
  <div class="camera-head">
    <h2>{title(camera)}</h2>
    <span class="camera-state" class:bad={!head.ok}>{head.state}</span>
    <span class="spacer"></span>
    {#if head.canSwitch}
      <button class="big" aria-label="Show {overlay.other} camera" onclick={() => overlay.toggle()}>
        {title(overlay.other)}
      </button>
    {/if}
    <button class="big close" aria-label="Close" onclick={() => overlay.close()}>✕</button>
  </div>
  <PreviewPane {live} {camera} />
</main>
