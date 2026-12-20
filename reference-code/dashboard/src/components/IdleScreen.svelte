<script lang="ts">
  interface Props {
    now: number;
    onstart: () => void;
  }
  let { now, onstart }: Props = $props();
  const clock = $derived(new Date(now).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
</script>

<main class="center idle">
  <div class="clock">{clock}</div>
  <button class="huge primary" onclick={onstart}>Start workout</button>
</main>
