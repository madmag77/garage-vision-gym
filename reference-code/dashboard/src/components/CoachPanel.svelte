<script lang="ts">
  import { coachPanel } from "../lib/coach";
  import type { LiveState } from "../lib/types";

  interface Props {
    view: LiveState;
    now: number;
  }
  let { view, now }: Props = $props();
  const panel = $derived(coachPanel(view, now));
  // nothing a phone shows (it hides the counter and the rest/next text: the right section has them)
  const empty = $derived(
    panel.kind === "rest" ||
      panel.kind === "next" ||
      panel.kind === "timing" ||
      (panel.kind === "counting" && panel.strip.length === 0),
  );
</script>

<!-- the left section (form-feedback spec §6, layout A); on a phone the counter, rest and next-set panels hide (the
     right section shows the same) and the cards and the cue strip go under the buttons -->
<section class="coach" class:empty>
  {#if panel.kind === "counting"}
    <div class="coach-count">
      <div class="coach-set">{panel.label}</div>
      {#if panel.bySide}
        <div class="coach-reps sides">
          <span><small>L</small>{panel.bySide.left}</span><span class="slash">/</span><span
            ><small>R</small>{panel.bySide.right}</span
          >
        </div>
      {:else}
        <div class="coach-reps">{panel.reps}</div>
      {/if}
      {#if panel.partial > 0}<div class="coach-partial">+{panel.partial} partial</div>{/if}
    </div>
    {#if panel.strip.length > 0}
      <div class="coach-strip">
        <span class="coach-label">Cues</span>
        <span>{panel.strip.join(" · ")}</span>
      </div>
    {/if}
  {:else if panel.kind === "timing"}
    <div class="coach-count">
      <div class="coach-set">{panel.label}</div>
      <div class="coach-reps">{panel.timer}</div>
      <div class="rec">● REC</div>
    </div>
  {:else if panel.kind === "cards"}
    {#if panel.cues.length > 0}
      <div class="coach-card cues">
        <div class="coach-label">Your cues · {panel.exercise}</div>
        <ol class="coach-cues">
          {#each panel.cues as cue, i (i)}<li><span>{cue}</span></li>{/each}
        </ol>
      </div>
    {/if}
    {#if panel.last}
      <div class="coach-card">
        <div class="coach-head">
          <span class="coach-label">{panel.last.title}</span>
          <span class="coach-side">{panel.last.reps}</span>
        </div>
        <p class="coach-headline" class:good={panel.last.good}>{panel.last.headline}</p>
        {#if panel.last.tiles.length > 0}
          <div class="coach-tiles">
            {#each panel.last.tiles as tile (tile.key)}
              <div class="coach-tile">
                <div class="coach-tile-label">{tile.label}</div>
                <div class="coach-value {tile.tone}">{tile.value}</div>
                <div class="coach-aim">{tile.aim}</div>
                {#if tile.missedRep}<div class="coach-missed">{tile.missedRep}</div>{/if}
              </div>
            {/each}
          </div>
        {/if}
      </div>
    {/if}
  {:else if panel.kind === "rest"}
    <div class="coach-count coach-big">Rest <span>{panel.text}</span></div>
  {:else}
    <div class="coach-count coach-big"><span>{panel.text}</span></div>
  {/if}
</section>
