<script lang="ts">
  import { kg, stepWeight } from "../lib/format";

  interface Props {
    weight: number | null;
    category: string | undefined; // the exercise's: where an unknown weight starts (stepWeight)
    label: string;
    onchange: (weightKg: number) => Promise<void>;
  }
  let { weight, category, label, onchange }: Props = $props();
  const steps = [-2.5, -1, 1, 2.5];

  // Clicks faster than core answers: each step starts from the last weight asked for, and the requests go one
  // after another, so three quick +2.5s make +7.5.
  let asked: number | null = $state(null);
  let inflight = 0;
  let chain: Promise<void> = Promise.resolve();
  const shown = $derived(asked ?? weight);

  function step(delta: number): void {
    const target = stepWeight(shown, delta, category);
    asked = target;
    inflight += 1;
    chain = chain
      .then(() => onchange(target))
      .finally(() => {
        inflight -= 1;
        if (inflight === 0) asked = null;
      });
  }
</script>

<div class="weight">
  <div class="label">{label}</div>
  <div class="value">{kg(shown)}</div>
  <div class="steps">
    {#each steps as delta (delta)}
      <button class="big step" onclick={() => step(delta)}>{delta > 0 ? "+" : "−"}{Math.abs(delta)}</button>
    {/each}
  </div>
</div>
