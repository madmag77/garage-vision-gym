<script lang="ts">
  import type { Live } from "../lib/live.svelte";
  import type { Camera } from "../lib/protocol";

  interface Props {
    live: Live;
    camera: Camera;
  }
  let { live, camera }: Props = $props();
  const src = $derived(live.previews[camera] ?? null);
</script>

<!-- the picture only: CameraPanel (its CameraOverlay) asks core for it -->
<div class="preview">
  {#if src}
    <img {src} alt="{camera} camera" />
  {:else}
    <div class="nopreview dim">No picture from the {camera} camera yet</div>
  {/if}
</div>
