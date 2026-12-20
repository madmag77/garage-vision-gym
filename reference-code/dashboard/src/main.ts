import { mount } from "svelte";
import App from "./App.svelte";
import "./app.css";

// iOS Safari shows a button's :active (the pressed flash) only while some touchstart listener exists
document.addEventListener("touchstart", () => {}, { passive: true });

const target = document.getElementById("app");
if (target) mount(App, { target });
