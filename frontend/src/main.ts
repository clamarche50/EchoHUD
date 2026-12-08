import {documentControls} from "./task_work";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Client, type AudioControls, type CardEvent, type Contact, type PlanStep } from "./ws_client";
import { privacyControls } from "./privacy";
import { runtimePhase, Visualizer } from "./visualizer";
import { ActivityTicker } from "./activity_ticker";
import { WorkspaceView } from "./workspace";
import { bookmarkControls } from "./bookmarks";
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
const workspace = new WorkspaceView();
const taskSelect = el<HTMLSelectElement>("#active-task");
const taskTitle = el<HTMLInputElement>("#task-title");
const requests = new Set<string>();
function workspaceCommand(operation: string, values: Record<string, unknown>): string | undefined {
  const current = workspace.current;
  if (!current) return;
  const id = crypto.randomUUID();
  if (client.send("workspace", {operation, epoch: current.epoch, expected_task: current.active,
    command_id: id, ...values})) { requests.add(id); return id; }
}
const documents = documentControls(workspaceCommand);
const privacy = privacyControls(el, (action, payload) => client.send(action, payload));
const reference = el("#reference"), plan = el("#plan"), planList = el("#plan-steps");
const stepwise = el<HTMLInputElement>("#plan-stepwise");
let planSteps: PlanStep[] = [];
function renderPlan(steps: PlanStep[] | null | undefined): void {
  planSteps = steps ?? [];
  plan.hidden = planSteps.length === 0;
  stepwise.checked = false;
  planList.replaceChildren(...planSteps.map(step => {
    const row = document.createElement("li"), label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = true;
    box.dataset.index = String(step.index);
    box.setAttribute("aria-label", "Include step " + (step.index + 1));
    const text = document.createElement("span");
    text.textContent = (step.index + 1) + ". " + step.summary;
    const notes = [step.risk === "confirm" ? "needs approval" : "", step.undoable ? "" : "not undoable"]
      .filter(Boolean);
    label.append(box, text);
    if (notes.length) {
      const small = document.createElement("small");
      small.textContent = " · " + notes.join(" · ");
      text.append(small);
    }
    row.append(label);
    return row;
  }));
}
function chosenSteps(): number[] {
  return Array.from(planList.querySelectorAll<HTMLInputElement>("input[type=checkbox]"))
    .filter(box => box.checked).map(box => Number(box.dataset.index));
}
const bookmarks = bookmarkControls(el, workspaceCommand);
const groceryStatus = el("#grocery-status");
const groceryItems = el<HTMLTextAreaElement>("#grocery-items");
const groceryLocation = el<HTMLInputElement>("#grocery-location");
const groceryDevice = el<HTMLButtonElement>("#grocery-device");
groceryDevice.hidden = !navigator.geolocation;
groceryDevice.onclick = () => {
  const original = groceryLocation.value, task = workspace.current?.active;
  groceryDevice.disabled = true;
  groceryStatus.textContent = "Locating device…";
  navigator.geolocation.getCurrentPosition(position => {
    groceryDevice.disabled = false;
    if (workspace.current?.active !== task || groceryLocation.value !== original) return;
    const {latitude, longitude, accuracy} = position.coords;
    groceryLocation.value = latitude.toFixed(5) + ", " + longitude.toFixed(5);
    groceryStatus.textContent = "Device location accuracy: about " + Math.ceil(accuracy) + " m.";
  }, () => {
    groceryDevice.disabled = false;
    groceryStatus.textContent = "Device location unavailable. Enter an area or leave it blank for approximate IP location.";
  }, {timeout: 8000, maximumAge: 60000});
};
let groceryCommand: string | undefined;
el<HTMLFormElement>("#grocery-form").onsubmit = event => {
  event.preventDefault();
  if (groceryCommand || groceryDevice.disabled) return;
  const items = groceryItems.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (!items.length || items.length > 20 || items.some(item => item.length > 80)) {
    groceryStatus.textContent = "Enter 1–20 items, each up to 80 characters.";
    return;
  }
  const location = groceryLocation.value.trim();
  groceryCommand = workspaceCommand("grocery_search", {request: {items, location}});
  groceryStatus.textContent = groceryCommand ? "Preparing search…" : "Reconnect to search.";
};
taskSelect.onchange = () => {
  workspaceCommand("switch", {task_id: taskSelect.value});
  taskSelect.value = workspace.current?.active ?? "";
};
el<HTMLFormElement>("#workspace").onsubmit = e => {
  e.preventDefault();
  if (taskTitle.value.trim()) workspaceCommand("create", {title: taskTitle.value.trim()});
};
function renderConflicts(): void {
  const holder = el("#local-drafts");
  holder.replaceChildren();
  for (const [key, edit] of workspace.conflicts()) {
    const article = document.createElement("article"), title = document.createElement("h2");
    title.textContent = edit.title + " · unsent edit";
    const text = document.createElement("textarea");
    text.readOnly = true;
    text.value = edit.body;
    text.setAttribute("aria-label", "Recovered text");
    const discard = document.createElement("button");
    discard.textContent = "Discard local edit";
    discard.onclick = () => { workspace.discard(key); renderConflicts(); };
    article.append(title, text, discard);
    holder.append(article);
  }
}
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
  if (!workspace.current && isTauri() && backendPid) {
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
  title.textContent = event.position ? event.position + ". " + event.title : event.title;
  const body = document.createElement(event.editable ? "textarea" : "p");
  if (body instanceof HTMLTextAreaElement) {
    body.value = workspace.body(event);
    body.oninput = () => workspace.edit(event, body.value);
    body.setAttribute("aria-label", event.title);
  } else body.textContent = event.body;
  article.append(title, body);
  if (workspace.current?.bookmarks && event.list_id && event.position) {
    const add = document.createElement("button");
    add.textContent = "Add file to bookmark";
    add.onclick = () => {
      trace.hidden = false;
      toggle.setAttribute("aria-expanded","true");
      bookmarks.addFile(event.body);
      resize();
    };
    article.append(add);
  }
  if (workspace.current?.bookmarks && event.bookmark_editor) {
    const open = document.createElement("button");
    open.textContent = "Open bookmark form";
    const id = event.bookmark_editor;
    open.onclick = () => {
      trace.hidden = false;
      toggle.setAttribute("aria-expanded","true");
      bookmarks.edit(id);
      resize();
    };
    article.append(open);
  }
  if (event.restored) {
    const note = document.createElement("p");
    note.textContent = "Saved result. Request a fresh preview to run an action.";
    article.append(note);
  }
  if (workspace.current && !event.clarification && body instanceof HTMLTextAreaElement) {
    const save = document.createElement("button");
    save.textContent = "Save draft";
    save.onclick = () => workspaceCommand("save_draft", {card_id: event.card_id,
      revision: event.revision ?? 1, body: body.value});
    article.append(save);
  }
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
  const sameList = event.list_id && Array.from(cards.children).filter(
    (other): other is HTMLElement => other instanceof HTMLElement && other.dataset.list === event.list_id);
  if (event.list_id && event.position && sameList) {
    article.dataset.list = event.list_id;
    article.dataset.position = String(event.position);
    const later = sameList.find(other => Number(other.dataset.position) > event.position!);
    const last = sameList.at(-1);
    if (later) later.before(article);
    else if (last) last.after(article);
    else cards.prepend(article);
  } else cards.prepend(article);
  resize();
}
function settings(): void {
  if (!dialog.open) dialog.showModal();
  client.send("calendar_account", {action: "status"});
  privacy.refresh();
  resize();
}
let audio: AudioControls | undefined;
function renderControls(value?: AudioControls): void {
  audio = value;
  el("#source").hidden = !value?.source_label;
  el("#source").textContent = value?.source_label ? "Source · " + value.source_label : "";
  el("#floor").hidden = !value?.can_listen;
  el("#silence").hidden = !value?.audio_enabled;
  el("#cancel-task").hidden = !value?.generation_id;
}
let pinId: string | undefined;
function prepareSource(): void {
  if (!workspace.current || document.hasFocus()) return;
  pinId = crypto.randomUUID();
  client.send("pin_source", {pin_id: pinId});
}
function floorCommand(action: "take_floor" | "stop_audio" | "cancel_task"): void {
  if (audio) client.send(action, {task_id: audio.task_id, generation_id: audio.generation_id,
    ...(action === "take_floor" && pinId ? {pin_id: pinId} : {})});
  pinId = undefined;
}
el("#floor").onpointerenter = prepareSource;
el("#floor").onclick = () => floorCommand("take_floor");
el("#silence").onclick = () => floorCommand("stop_audio");
el("#cancel-task").onclick = () => floorCommand("cancel_task");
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
      privacy.refresh();
    }
    switch (event.type) {
      case "workspace_snapshot": {
        if (!workspace.snapshot(event)) break;
        bookmarks.snapshot(event);
        documents.snapshot(event.active, event.task_work === true);
        el("#groceries").hidden = event.grocery_search !== true;
        el("#workspace").hidden = false;
        taskSelect.replaceChildren(...event.tasks.map(t => new Option(t.title, t.task_id)));
        taskSelect.value = event.active;
        const ids = new Set(event.cards.map(c => "card-" + c.card_id));
        for (const article of Array.from(cards.children)) if (!ids.has(article.id)) article.remove();
        for (const card of event.cards) showCard(card);
        renderConflicts();
        resize();
        break;
      }
      case "workspace_ack":
        if (documents.ack(event.command_id,event.detail)) { requests.delete(event.command_id); break; }
        if (event.command_id === groceryCommand) {
          groceryStatus.textContent = event.detail;
          requests.delete(event.command_id);
          groceryCommand = undefined;
          break;
        }
        bookmarks.ack(event.command_id,event.accepted,event.detail);
        if (requests.delete(event.command_id)) el("#workspace-status").textContent =
          event.detail || (event.accepted ? "Saved." : "Refresh and try again.");
        break;
      case "audio_controls":
        renderControls(event);
        break;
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
      case "privacy":
        privacy.render(event);
        resize();
        break;
      case "reference":
        reference.textContent = "Using: " + event.label;
        reference.title = event.label;
        reference.hidden = false;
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
        if (event.role === "user") { keepCollapsed = false; reference.hidden = true; }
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
        renderPlan(event.steps);
        el("#voice-lock-note").hidden = !event.voice_lock;
        approval.hidden = false;
        dialog.close();
        resize();
        break;
    }
  },
  () => {
    renderControls();
    workspace.disconnect();
    bookmarks.offline();
    groceryCommand = undefined;
    groceryStatus.textContent = "";
    el("#groceries").hidden = true;
    documents.snapshot("",false);
    pinId = undefined;
    requests.clear();
    el("#workspace").hidden = true;
    el("#local-drafts").replaceChildren();
    cards.replaceChildren();
    listening = false;
    hasAgentStates = false;
    muted = false;
    visualizer.phase("offline");
    controls(false);
    pending = "";
    approval.hidden = true;
    reference.hidden = true;
    renderPlan([]);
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
    const steps = chosenSteps();
    if (approved && planSteps.length && !steps.length) {
      el("#summary").textContent = "Keep at least one step, or choose Cancel.";
      return;
    }
    client.send("confirm_action", { action_id: actionId, approved,
      ...(approved && !guestEditor.hidden ? {attendees: [...guests]} : {}),
      ...(approved && planSteps.length ? {steps, stepwise: stepwise.checked} : {}) });
  };
}
if (isTauri()) {
  const minimize = el<HTMLButtonElement>("#minimize");
  minimize.hidden = false;
  minimize.onclick = () => { void invoke("set_hud_visible", { visible: false }); };
  void listen<string>("tray-action", ({ payload }) => {
    if (payload === "prepare-listen") prepareSource();
    if (payload === "settings") settings();
    if (payload === "listen") {
      if (audio) floorCommand("take_floor"); else client.send("trigger_listen");
    }
    if (payload === "mute") client.send("toggle_mute");
    if (payload === "pause") privacy.togglePause();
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
