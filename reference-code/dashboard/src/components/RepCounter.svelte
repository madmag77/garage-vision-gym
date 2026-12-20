<script lang="ts">
  import { duration } from "../lib/format";
  import type { SetView } from "../lib/types";

  interface Props {
    set: SetView | null;
    position: number;
    rest: number | null;
    perSide: boolean;
    timer: string | null; // a manual set in progress: its running time (nothing is counted)
    heart: string | null; // "♥ 128" while fresh (format.heartRateText)
  }
  let { set, position, rest, perSide, timer, heart }: Props = $props();
</script>

<div class="counter" class:live={set !== null}>
  <div class="label">Set {position}{#if heart}<span class="heart">{heart}</span>{/if}</div>
  {#if set === null}
    {#if rest !== null}
      <div class="rest">Rest <span>{duration(rest)}</span></div>
    {:else if perSide}
      <div class="reps sides dim"><span><small>L</small>0</span><span class="slash">/</span><span><small>R</small>0</span></div>
    {:else}
      <div class="reps dim">0</div>
    {/if}
  {:else if timer !== null}
    <div class="reps">{timer}</div>
    <div class="rec">● REC</div>
  {:else if set.reps_by_side}
    <div class="reps sides">
      <span><small>L</small>{set.reps_by_side.left}</span><span class="slash">/</span><span
        ><small>R</small>{set.reps_by_side.right}</span
      >
    </div>
  {:else}
    <div class="reps">{set.reps}</div>
  {/if}
  {#if set && set.partial_reps > 0}<div class="partial">+{set.partial_reps} partial</div>{/if}
</div>
