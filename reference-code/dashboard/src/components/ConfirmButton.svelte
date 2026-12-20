<script lang="ts">
  // "Click/Tap again to confirm" (user decision B): the first press arms the button for 3 s, the second one acts. A
  // second press within 400 ms of arming is the tail of a double-click or double tap and is ignored (Confirm,
  // lib/confirm.ts).
  import { Confirm } from "../lib/confirm";
  import { pointerVerb } from "../lib/pointer";

  interface Props {
    label: string;
    onconfirm: () => void;
    kind?: "danger" | "plain";
    disabled?: boolean;
  }
  let { label, onconfirm, kind = "danger", disabled = false }: Props = $props();
  const confirm = new Confirm();
  const again = pointerVerb() === "tap" ? "Tap again to confirm" : "Click again to confirm";
  let armed = $state(false);
  let timer: ReturnType<typeof setTimeout> | undefined;

  function disarm(): void {
    clearTimeout(timer);
    confirm.disarm();
    armed = false;
  }

  function click(): void {
    const result = confirm.click(performance.now());
    if (result === "confirmed") {
      disarm();
      onconfirm();
    } else if (result === "armed") {
      armed = true;
      timer = setTimeout(disarm, 3000);
    }
  }

  $effect(() => {
    if (disabled) disarm();
  });
  $effect(() => () => clearTimeout(timer));
</script>

<button class="big confirm {kind}" class:armed {disabled} onclick={click}>
  {armed ? again : label}
</button>
