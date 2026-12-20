<script lang="ts">
  import { heartRateText, manualTimer, secondsSince } from "../lib/format";
  import type { LiveState } from "../lib/types";
  import ConfirmButton from "./ConfirmButton.svelte";
  import CoachPanel from "./CoachPanel.svelte";
  import RepCounter from "./RepCounter.svelte";
  import SetTable from "./SetTable.svelte";
  import WeightControl from "./WeightControl.svelte";

  interface Props {
    view: LiveState;
    now: number;
    onweight: (weightKg: number) => Promise<void>;
    onendset: () => void;
    onchange: () => void;
    onend: () => void;
  }
  let { view, now, onweight, onendset, onchange, onend }: Props = $props();

  const open = $derived(view.sets.find((s) => s.open) ?? null);
  const position = $derived(open ? open.position : (view.next?.position ?? 1));
  const weight = $derived(open ? open.weight_kg : (view.next?.weight_kg ?? null));
  const rest = $derived(open ? null : secondsSince(view.rest_since, now));
  const heart = $derived(heartRateText(view.heart_rate, now));
  const timer = $derived(manualTimer(view, now)?.timer ?? null); // a manual set: started and ended by the lifter
</script>

<main class="workout">
  <CoachPanel {view} {now} />
  <section class="right">
    <h1 class="exercise">{view.exercise?.name ?? ""}</h1>
    <RepCounter set={open} {position} {rest} {heart} perSide={view.exercise?.per_side ?? false} {timer} />
    <WeightControl
      {weight}
      category={view.exercise?.category}
      label={open ? "This set" : "Next set"}
      onchange={onweight}
    />
    <div class="table">
      <SetTable
        sets={view.sets}
        last={view.last_session}
        earlier={view.earlier_sessions ?? []}
        exercise={view.exercise}
        next={open ? null : (view.next?.position ?? null)}
      />
    </div>
    <div class="actions">
      <ConfirmButton label="End set" kind="plain" disabled={open === null} onconfirm={onendset} />
      <button class="big secondary" onclick={onchange}>Change exercise</button>
      <ConfirmButton label="End workout" onconfirm={onend} />
    </div>
  </section>
</main>
