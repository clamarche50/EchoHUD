import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Client, type CardEvent, type Contact } from "./ws_client";
import { runtimePhase, Visualizer } from "./visualizer";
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
const recognizer = el<HTMLSelectElement>("#recognizer");
let recognizerEdited = false;
let savedRecognizer = "multilingual";
recognizer.onchange = () => { recognizerEdited = true; };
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
let hasAgentStates = false;
let muted = false;
let listening = false;
const guestEditor = el("#meeting-guests"), picker = el("#contact-picker");
const emailInput = el<HTMLInputElement>("#guest-email"), filterInput = el<HTMLInputElement>("#contact-search");
let guests = new Set<string>();
const contacts = new Map<string, Contact>();
function guestRow(label: string, add: boolean, email: string): HTMLElement {
  const row = document.createElement("div"), name = document.createElement("span");
  row.className = "guest-row";
  name.textContent = label;
  const button = document.createElement("button");
  button.textContent = add ? "+" : "×";
  button.setAttribute("aria-label", (add ? "Add " : "Remove ") + email);
  button.disabled = add && guests.has(email);
  button.onclick = () => changeGuest(email, add);
  row.append(name, button);
  return row;
}
function renderGuests(): void {
  el("#guest-list").replaceChildren(...Array.from(guests, email => guestRow(email, false, email)));
  const query = filterInput.value.trim().toLowerCase();
  const matches = Array.from(contacts.values()).filter(c => (c.name + " " + c.email).toLowerCase().includes(query));
  el("#contact-list").replaceChildren(...matches.map(c => guestRow(c.name === c.email ? c.email : c.name + " · " + c.email, true, c.email)));
  resize();
}
function changeGuest(email: string, add: boolean): void {
  if (add) guests.add(email); else guests.delete(email);
  client.send("meeting_guests", {action_id: pending, attendees: [...guests]});
  renderGuests();
}
function loadContacts(more: boolean): void {
  if (!pending) return;
  el<HTMLButtonElement>("#contact-more").disabled = true;
  el<HTMLButtonElement>("#contact-open").disabled = true;
  el("#guest-status").textContent = "Loading contacts…";
  picker.hidden = false;
  client.send("meeting_contacts", {action_id: pending, more});
  resize();
}
el("#guest-form").onsubmit = e => {
  e.preventDefault();
  changeGuest(emailInput.value.trim().toLowerCase(), true);
  emailInput.value = "";
};
el("#contact-open").onclick = () => { contacts.clear(); loadContacts(false); };
el("#contact-more").onclick = () => loadContacts(true);
filterInput.oninput = renderGuests;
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
  if (event.clarification && body instanceof HTMLTextAreaElement) {
    body.maxLength = 2000;
    body.placeholder = "Type your reply";
    for (const option of event.choices) {
      const button = document.createElement("button");
      button.textContent = option;
      button.onclick = () => { body.value = option; body.focus(); };
      article.append(button);
    }
    const voice = document.createElement("button");
    voice.textContent = "Reply by voice";
    voice.onclick = () => client.send("card_choice", {card_id: event.card_id, choice: "Listen", text: ""});
    article.append(voice);
  }
  for (const choice of event.clarification ? ["Send", "Cancel"] : event.choices) {
    const button = document.createElement("button");
    button.textContent = choice;
    button.onclick = async () => {
      if (event.clarification && choice === "Send" && body instanceof HTMLTextAreaElement && !body.value.trim()) { body.focus(); return; }
      if (choice === "Replace") await allowSourceFocus();
      const sent = client.send("card_choice", {
        card_id: event.card_id,
        choice,
        text: body instanceof HTMLTextAreaElement ? body.value : "",
      });
      if (sent && !event.clarification) article.querySelectorAll("button").forEach(b => { b.disabled = true; });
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
      case "agent_state":
        hasAgentStates = true;
        if (!muted || (event.state !== "idle" && event.state !== "listening")) {
          ticker.phase(event);
          visualizer.phase(event.state);
        }
        break;
      case "calendars":
        el<HTMLFieldSetElement>("#calendars").disabled = event.busy;
        for (const [provider, name] of [["google", "Google Calendar"], ["outlook", "Outlook"]]) {
          const button = el<HTMLButtonElement>("#" + provider);
          const action = event.linked[provider] ? "disconnect" : "connect";
          button.textContent = (action === "connect" ? "Connect " : "Disconnect ") + name;
          button.onclick = () => client.send("calendar_account", {provider, action});
        }
        el("#calendar-status").textContent = [event.detail, event.linked.google, event.linked.outlook]
          .filter(Boolean).join("\n");
        resize();
        break;
      case "card":
        showCard(event);
        break;
      case "state":
        if (event.state === "LISTENING" && !event.muted && !listening && isTauri()) {
          void invoke("set_hud_visible", { visible: true });
        }
        listening = event.state === "LISTENING";
        backendPid = event.backend_pid;
        const unmuted = muted && !event.muted;
        muted = event.muted;
        el("#state").textContent = event.muted
          ? "MUTED"
          : event.state === "THINKING" ? "PROCESSING" : event.state.replace("_", " ");
        const quiet = muted && (event.state === "IDLE" || event.state === "LISTENING");
        if (!hasAgentStates || ["CONFIRMATION", "ERROR", "SPEAKING"].includes(event.state) || quiet || unmuted) {
          visualizer.phase(quiet ? "offline" : runtimePhase[event.state]);
        }
        if (event.state !== "CONFIRMATION" && pending) {
          pending = "";
          approval.hidden = true;
          resize();
        }
        if (quiet || unmuted || event.state === "ERROR" || event.state === "CONFIRMATION" || !hasAgentStates) {
          ticker.reset(quiet ? "offline" : runtimePhase[event.state],
            quiet ? "Microphone muted" : event.detail ?? ({
              IDLE: "Standby", LISTENING: "Listening…", THINKING: "Processing…",
              TOOL_CALL: "Running tool…", SPEAKING: "Responding…", ERROR: "Voice error",
              CONFIRMATION: "Awaiting approval",
            })[event.state]);
        }
        savedRecognizer = event.recognizer ?? "multilingual";
        if (!recognizerEdited) recognizer.value = savedRecognizer;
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
        ticker.update(event.step, hasAgentStates || muted || !!pending);
        break;
      case "spectrum":
        visualizer.spectrum(event.source, event.bands, event.rms);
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
      case "meeting_contacts":
        if (event.action_id !== pending) break;
        for (const c of event.contacts) contacts.set(c.email.toLowerCase(), {...c, email: c.email.toLowerCase()});
        el<HTMLButtonElement>("#contact-open").disabled = false;
        el<HTMLButtonElement>("#contact-more").disabled = false;
        el("#contact-more").hidden = !event.more;
        el("#guest-status").textContent = event.detail || (contacts.size ? "" : "No contacts with email addresses.");
        renderGuests();
        break;
      case "confirmation_request":
      case "confirmation":
        if (pending !== event.action_id) {
          contacts.clear();
          filterInput.value = emailInput.value = "";
          picker.hidden = el("#contact-more").hidden = true;
          el<HTMLButtonElement>("#contact-open").disabled = false;
          el("#guest-status").textContent = "";
        }
        guestEditor.hidden = event.attendees == null;
        guests = new Set(event.attendees ?? []);
        renderGuests();
        selectionApproval = event.tool_name === "selected_text";
        pending = event.action_id;
        if (event.tool_name !== "stop_response") {
          trace.hidden = true;
          toggle.setAttribute("aria-expanded", "false");
        }
        el("#approve").textContent = event.tool_name === "stop_response" ? "Stop" : "Approve";
        el("#deny").textContent = event.tool_name === "stop_response" ? "Keep speaking" : "Cancel";
        el("#summary").textContent = event.summary;
        approval.hidden = false;
        dialog.close();
        resize();
        break;
    }
  },
  () => {
    cards.replaceChildren();
    listening = false;
    hasAgentStates = false;
    muted = false;
    visualizer.phase("offline");
    controls(false);
    pending = "";
    approval.hidden = true;
    resize();
    el("#state").textContent = "OFFLINE";
    ticker.reset("offline", (!backendWasOnline && startupMessage) || "Reconnecting to backend");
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
dialog.onclose = () => { recognizerEdited = false; recognizer.value = savedRecognizer; resize(); };
threshold.oninput = () => {
  el("#threshold-value").textContent = Number(threshold.value).toFixed(2);
};
el("#preferences").onsubmit = (event) => {
  event.preventDefault();
  if (
    client.send("update_config", {
      ...(recognizerEdited ? {recognizer: recognizer.value} : {}),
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
    if (!actionId || actionId !== pending) return;
    if (approved && !guestEditor.hidden && emailInput.value.trim()) {
      if (!emailInput.reportValidity()) return;
      guests.add(emailInput.value.trim().toLowerCase());
      emailInput.value = "";
      renderGuests();
    }
    client.send("confirm_action", { action_id: actionId, approved,
      ...(approved && !guestEditor.hidden ? {attendees: [...guests]} : {}) });
  };
}
if (isTauri()) {
  const minimize = el<HTMLButtonElement>("#minimize");
  minimize.hidden = false;
  minimize.onclick = () => { void invoke("set_hud_visible", { visible: false }); };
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
