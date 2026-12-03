import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Client, type CardEvent } from "./ws_client";
import { Visualizer } from "./visualizer";
import { ActivityTicker } from "./activity_ticker";
import "./styles.css";

function el<T extends HTMLElement>(selector: string): T {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error("Missing HUD element " + selector);
  return node;
}
const visualizer = new Visualizer(el("canvas"));
const ticker = new ActivityTicker(el("#activity"), el("#duration"), el("ol"));
const dialog = el<HTMLDialogElement>("dialog");
const trace = el("#trace"),
  approval = el("#approval"),
  toggle = el("#trace-toggle");
const threshold = el<HTMLInputElement>("#threshold"),
  model = el<HTMLInputElement>("#model");
let pending = "",
  connected = false;
const main = el("main"), cards = el("#cards");
let lastSize = "";
let keepCollapsed = false;
let startupMessage = "";
let backendWasOnline = false;
let backendPid: number | undefined;
let selectionApproval = false;
async function allowSourceFocus(): Promise<void> {
  if (isTauri() && backendPid) {
    await invoke("allow_source_focus", { pid: backendPid }).catch(() => {});
  }
}
function resize(): void {
  const height = Math.ceil(dialog.open ? Math.max(255, dialog.scrollHeight + 32) : main.offsetHeight);
  const expanded = !trace.hidden || !approval.hidden || cards.childElementCount > 0;
  const key = height + "/" + expanded;
  if (isTauri() && key !== lastSize) {
    lastSize = key;
    void invoke("resize_hud", { height, expanded }).catch(() => { lastSize = ""; });
  }
}
new ResizeObserver(resize).observe(main);

function showCard(event: CardEvent): void {
  const old = document.getElementById("card-" + event.card_id);
  if (event.removed) {
    old?.remove();
    resize();
    return;
  }
  if (old) return;
  const article = document.createElement("article");
  article.id = "card-" + event.card_id;
  const title = document.createElement("h2");
  title.textContent = event.title;
  const body = document.createElement(event.editable ? "textarea" : "p");
  if (body instanceof HTMLTextAreaElement) {
    body.value = event.body;
    body.setAttribute("aria-label", event.title);
  } else body.textContent = event.body;
  article.append(title, body);
  for (const choice of event.choices) {
    const button = document.createElement("button");
    button.textContent = choice;
    button.onclick = async () => {
      if (choice === "Replace") await allowSourceFocus();
      const sent = client.send("card_choice", {
        card_id: event.card_id,
        choice,
        text: body instanceof HTMLTextAreaElement ? body.value : "",
      });
      if (sent) article.querySelectorAll("button").forEach(b => { b.disabled = true; });
    };
    article.append(button);
  }
  cards.prepend(article);
  resize();
}
function settings(): void {
  if (!dialog.open) dialog.showModal();
  client.send("calendar_account", {action: "status"});
  resize();
}
function controls(online: boolean): void {
  connected = online;
  el<HTMLFieldSetElement>("#calendars").disabled = !online;
  for (const id of ["#mute", "#save", "#approve", "#deny"])
    el<HTMLButtonElement>(id).disabled = !online;
}
const client = new Client(
  (event) => {
    if (!connected) {
      backendWasOnline = true;
      controls(true);
      if (dialog.open) client.send("calendar_account", {action: "status"});
    }
    switch (event.type) {
      case "calendars":
        el<HTMLFieldSetElement>("#calendars").disabled = event.busy;
        for (const [provider, name] of [["google", "Google Calendar"], ["outlook", "Outlook"]]) {
          const button = el<HTMLButtonElement>("#" + provider);
          const action = event.linked[provider] ? "disconnect" : "connect";
          button.textContent = (action === "connect" ? "Connect " : "Disconnect ") + name;
          button.onclick = () => client.send("calendar_account", {provider, action});
        }
        el("#calendar-status").textContent = [event.detail, ...Object.values(event.linked)]
          .filter(Boolean).join(" · ");
        resize();
        break;
      case "card":
        showCard(event);
        break;
      case "state":
        backendPid = event.backend_pid;
        el("#state").textContent = event.muted
          ? "MUTED"
          : event.state.replace("_", " ");
        visualizer.state(event.state);
        if (event.state !== "CONFIRMATION" && pending) {
          pending = "";
          approval.hidden = true;
          resize();
        }
        if (
          event.state === "ERROR" ||
          event.state === "IDLE" ||
          event.state === "LISTENING"
        ) {
          el("#activity").textContent =
            event.detail ?? (event.state === "IDLE" ? "Standby" : "Listening…");
          el("#duration").textContent = "";
          el(".ticker").classList.remove("running");
        }
        if (!dialog.open) {
          threshold.value = String(event.wake_threshold);
          model.value = event.llm_model;
          el("#threshold-value").textContent = event.wake_threshold.toFixed(2);
        }
        el("#mute").textContent = event.muted
          ? "Unmute microphone"
          : "Mute microphone";
        break;
      case "activity":
        ticker.update(event.step);
        break;
      case "spectrum":
        visualizer.spectrum(event.bands);
        break;
      case "transcript":
        if (event.role === "user") keepCollapsed = false;
        el("#transcript-heading").textContent = event.role === "user" ? "You said" : "Response";
        el("#transcript").textContent = event.text;
        if (event.role === "assistant" && !keepCollapsed && !pending && !dialog.open) {
          trace.hidden = false;
          toggle.setAttribute("aria-expanded", "true");
        }
        break;
      case "confirmation":
        selectionApproval = event.tool_name === "selected_text";
        pending = event.action_id;
        trace.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
        el("#summary").textContent = event.summary;
        approval.hidden = false;
        dialog.close();
        resize();
        break;
    }
  },
  () => {
    cards.replaceChildren();
    controls(false);
    pending = "";
    approval.hidden = true;
    resize();
    el("#state").textContent = "OFFLINE";
    el("#activity").textContent = (!backendWasOnline && startupMessage) || "Reconnecting to backend";
  },
);
toggle.onclick = () => {
  trace.hidden = !trace.hidden;
  keepCollapsed = trace.hidden;
  toggle.setAttribute("aria-expanded", String(!trace.hidden));
  resize();
};
el("#settings").onclick = settings;
el("#close").onclick = () => dialog.close();
dialog.onclose = resize;
threshold.oninput = () => {
  el("#threshold-value").textContent = Number(threshold.value).toFixed(2);
};
el("#preferences").onsubmit = (event) => {
  event.preventDefault();
  if (
    client.send("update_config", {
      wake_threshold: Number(threshold.value),
      llm_model: model.value.trim(),
    })
  )
    dialog.close();
};
el("#mute").onclick = () => client.send("toggle_mute");
for (const [id, approved] of [
  ["#approve", true],
  ["#deny", false],
] as const) {
  el(id).onclick = async () => {
    const actionId = pending;
    if (approved && selectionApproval) await allowSourceFocus();
    if (actionId && actionId === pending)
      client.send("confirm_action", { action_id: actionId, approved });
  };
}
if (isTauri()) {
  void listen<string>("tray-action", ({ payload }) => {
    if (payload === "settings") settings();
    if (payload === "listen") client.send("trigger_listen");
    if (payload === "mute") client.send("toggle_mute");
  });
}
controls(false);
if (isTauri()) {
  const refreshStartup = async () => {
    if (backendWasOnline) return;
    const status = await invoke<string>("startup_status").catch(() => "");
    if (!backendWasOnline && status) {
      startupMessage = status;
      el("#activity").textContent = status;
      el("#activity").title = status;
    }
  };
  window.setInterval(() => { void refreshStartup(); }, 1000);
}
client.connect();
