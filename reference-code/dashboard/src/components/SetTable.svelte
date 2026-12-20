<script lang="ts">
  import { pastDate, setHeartRate, setRows, tableSetText } from "../lib/format";
  import type { CurrentExercise, LastSession, SetView } from "../lib/types";

  interface Props {
    sets: SetView[];
    last: LastSession | null;
    earlier: LastSession[]; // the sessions before `last`, newest first: shown beside it
    exercise: CurrentExercise | null; // a manual one's sets read by its measure ("40 m · 60 kg")
    next: number | null; // the next set's position while none is open: its row is marked "next"
  }
  let { sets, last, earlier, exercise, next }: Props = $props();

  // last time and up to two sessions before it, side by side: a heavier and a lighter day both stay in view
  const past = $derived(last ? [last, ...earlier] : []);
  const rows = $derived(setRows(sets, past, next));
  let table: HTMLTableElement | undefined = $state();
  // The set being done (the open set, else the next one, else today's latest) stays in view, with the rows above it
  // where they fit: scrolled to the last row, the old sessions' extra sets pushed today's out of view (2026-12-13).
  $effect(() => {
    void rows;
    const done = table?.querySelectorAll<HTMLElement>("tr.done");
    const row = table?.querySelector<HTMLElement>("tr.open, tr.next") ?? done?.[done.length - 1] ?? null;
    const box = table?.parentElement; // the .table box that scrolls: scrollIntoView would scroll the page too
    const head = table?.tHead?.offsetHeight ?? 0; // the sticky heading covers the top of the box
    if (!row || !box) return;
    if (row.offsetTop + row.offsetHeight > box.scrollTop + box.clientHeight) {
      box.scrollTop = row.offsetTop + row.offsetHeight - box.clientHeight;
    } else if (row.offsetTop - head < box.scrollTop) {
      box.scrollTop = row.offsetTop - head;
    }
  });
</script>

{#if rows.length > 0}
  <table class="sets" bind:this={table}>
    <thead>
      <tr><th>Set</th><th>Today</th><th>♥</th>{#each past as p (p.started_at)}<th>{pastDate(p.started_at)}</th>{/each}</tr>
    </thead>
    <tbody>
      {#each rows as row (row.position)}
        {@const isNext = !row.today && row.position === next}
        <tr class:open={row.today?.open} class:next={isNext} class:done={row.today && !row.today.open}>
          <td>{row.position}</td>
          <td>
            {#if row.today}{row.today.open && exercise?.manual ? "…" : tableSetText(row.today, exercise)}{:else if isNext}next{/if}
          </td>
          <td class="hr">{row.today ? setHeartRate(row.today) : ""}</td>
          {#each row.past as before, i (i)}
            <td class="dim">{before ? tableSetText(before, exercise) : ""}</td>
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
{/if}
