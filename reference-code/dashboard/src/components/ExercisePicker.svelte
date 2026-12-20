<script lang="ts">
  import type { Exercise } from "../lib/types";
  import { measureSuffix } from "../lib/format";
  import ConfirmButton from "./ConfirmButton.svelte";

  interface Props {
    exercises: Exercise[];
    current: string | null;
    onpick: (slug: string) => void;
    oncancel: (() => void) | null;
    onend: () => void;
  }
  let { exercises, current, onpick, oncancel, onend }: Props = $props();
</script>

<main class="picker">
  <h1>Choose the exercise</h1>
  <div class="grid">
    {#each exercises as ex (ex.slug)}
      <button class="big choice" class:current={ex.slug === current} onclick={() => onpick(ex.slug)}>
        {ex.name}{measureSuffix(ex)}
        {#if ex.per_side}<small>L / R</small>{/if}
      </button>
    {:else}
      <p class="dim">Loading the exercises…</p>
    {/each}
  </div>
  <div class="actions">
    {#if oncancel}<button class="big secondary" onclick={oncancel}>Back</button>{/if}
    <span class="spacer"></span>
    <ConfirmButton label="End workout" onconfirm={onend} />
  </div>
</main>
