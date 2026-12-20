<script lang="ts">
  import { onMount, untrack } from "svelte";
  import CameraPanel from "./components/CameraPanel.svelte";
  import ExercisePicker from "./components/ExercisePicker.svelte";
  import IdleScreen from "./components/IdleScreen.svelte";
  import StatusBar from "./components/StatusBar.svelte";
  import WorkoutScreen from "./components/WorkoutScreen.svelte";
  import type { Api } from "./lib/api";
  import type { Live } from "./lib/live.svelte";
  import { CameraOverlay } from "./lib/overlay.svelte";
  import type { Camera } from "./lib/protocol";
  import type { Exercise } from "./lib/types";

  interface Props {
    live: Live;
    api: Api;
  }
  let { live, api }: Props = $props();

  let exercises: Exercise[] = $state([]);
  let picking = $state(false);
  let error: string | null = $state(null);
  let now = $state(Date.now());
  const view = $derived(live.state);
  const overlay = new CameraOverlay({ showCameras: (cameras) => live.showCameras(cameras) }); // a closure: `live` is a prop

  onMount(() => {
    live.start();
    // one tick a second, on the second (the Pi renders this: no faster timers, no animations)
    let timer: ReturnType<typeof setTimeout>;
    const tick = () => {
      now = live.now();
      timer = setTimeout(tick, 1000 - (now % 1000) + 5);
    };
    tick();
    let retry: ReturnType<typeof setTimeout> | undefined;
    const loadExercises = async (): Promise<void> => {
      try {
        exercises = await api.exercises();
      } catch {
        retry = setTimeout(loadExercises, 5000); // core not up yet
      }
    };
    loadExercises();
    return () => {
      clearTimeout(timer);
      clearTimeout(retry);
      live.stop();
    };
  });

  let errorTimer: ReturnType<typeof setTimeout> | undefined;

  async function run(action: () => Promise<unknown>): Promise<void> {
    try {
      await action();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
      clearTimeout(errorTimer);
      errorTimer = setTimeout(() => (error = null), 6000);
    }
  }

  // closing the panel hands the focus back to the chip that shows that camera (when the bar still has it)
  let shown: Camera | null = null;
  $effect(() => {
    const camera = overlay.camera;
    if (camera === null && shown !== null) {
      document.querySelector<HTMLElement>(`.status .chip[data-camera="${shown}"]`)?.focus();
    }
    shown = camera;
  });

  $effect(() => {
    if (view?.state === "idle") picking = false;
    if (view === null || view.state === "idle") untrack(() => overlay.close()); // the workout ended: no chips either
  });
</script>

<div class="screen">
  <StatusBar {view} connected={live.connected} {now} open={overlay.camera} onchip={(camera) => overlay.open(camera)} />
  {#if overlay.camera !== null}
    <CameraPanel {live} {view} {overlay} />
  {:else if view === null}
    <main class="center"><p class="huge dim">Connecting…</p></main>
  {:else if view.state === "idle"}
    <IdleScreen {now} onstart={() => run(() => api.startSession())} />
  {:else if view.state === "watching" || picking}
    <ExercisePicker
      {exercises}
      current={view.exercise?.slug ?? null}
      onpick={(slug) =>
        run(async () => {
          await api.selectExercise(slug);
          picking = false;
        })}
      oncancel={view.exercise ? () => (picking = false) : null}
      onend={() => run(() => api.endSession())}
    />
  {:else}
    <WorkoutScreen
      {view}
      {now}
      onweight={(weightKg) => run(() => api.setWeight(weightKg))}
      onendset={() => run(() => api.endSet())}
      onchange={() => (picking = true)}
      onend={() => run(() => api.endSession())}
    />
  {/if}
  {#if error}<div class="toast" role="alert">{error}</div>{/if}
</div>
