import type {PrivacyStatus} from "./ws_client";

type Send = (action: "privacy" | "memory" | "voice_enrollment", payload: Record<string, unknown>) => boolean;
type Find = <T extends HTMLElement>(selector: string) => T;

const switches = ["follow_up", "moments", "recall", "owner_lock", "suggest_facts"] as const;

/** Privacy switches, remembered facts, routines and voice enrolment in the settings dialog. */
export function privacyControls(el: Find, send: Send) {
  let current: PrivacyStatus | undefined;
  const status = el("#privacy-status");
  const days = el<HTMLSelectElement>("#privacy-recall_days");
  const deleteAll = el<HTMLButtonElement>("#delete-all");
  let armed: number | undefined;

  function change(values: Record<string, unknown>): void {
    status.textContent = send("privacy", {operation: "set", ...values}) ? "Saving…" : "Reconnect to change settings.";
  }
  for (const name of switches) {
    const box = el<HTMLInputElement>("#privacy-" + name);
    box.onchange = () => change({[name]: box.checked});
  }
  days.onchange = () => change({recall_days: Number(days.value)});
  el("#pause-all").onclick = () => change({paused: !(current?.paused ?? false)});
  el("#delete-recall").onclick = () => change({operation: "delete_recall"});
  deleteAll.onclick = () => {
    if (armed === undefined) {
      deleteAll.textContent = "Click again to delete everything";
      armed = window.setTimeout(() => { armed = undefined; deleteAll.textContent = "Delete all assistant data"; }, 4000);
      return;
    }
    window.clearTimeout(armed);
    armed = undefined;
    deleteAll.textContent = "Delete all assistant data";
    change({operation: "delete_all"});
  };
  el("#enrol").onclick = () => {
    const enrolling = current?.enrolling ?? false;
    send("voice_enrollment", {operation: enrolling ? "cancel" : "start"});
  };
  el("#forget-voice").onclick = () => send("voice_enrollment", {operation: "forget"});
  const newFact = el<HTMLInputElement>("#fact-new");
  el("#fact-add").onclick = () => {
    const text = newFact.value.trim();
    if (text && send("memory", {operation: "add", text})) newFact.value = "";
  };
  el("#forget-all").onclick = () => send("memory", {operation: "forget_all"});

  function render(event: PrivacyStatus): void {
    current = event;
    for (const name of switches) el<HTMLInputElement>("#privacy-" + name).checked = event[name];
    el<HTMLInputElement>("#privacy-owner_lock").disabled = !event.enrolled;
    if (![...days.options].some(o => Number(o.value) === event.recall_days))
      days.append(new Option(event.recall_days + " days", String(event.recall_days)));
    days.value = String(event.recall_days);
    days.disabled = !event.recall;
    el("#pause-all").textContent = event.paused ? "Resume everything" : "Pause everything";
    el("#privacy").classList.toggle("paused", event.paused);
    const script = el("#enrolment-script");
    script.hidden = !event.enrolling;
    script.textContent = event.enrolment_script;
    el("#enrol").textContent = event.enrolling ? "Cancel recording" : event.enrolled ? "Record my voice again" : "Record my voice";
    el("#forget-voice").hidden = !event.enrolled;
    status.textContent = event.detail;
    el("#fact-list").replaceChildren(...event.facts.map(fact => {
      const row = document.createElement("li"), text = document.createElement("input");
      text.value = fact.text;
      text.maxLength = 300;
      text.title = fact.source;
      text.setAttribute("aria-label", "Remembered fact");
      text.onchange = () => {
        if (text.value.trim()) send("memory", {operation: "edit", fact_id: fact.fact_id, text: text.value.trim()});
      };
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "Forget " + fact.text);
      remove.onclick = () => send("memory", {operation: "delete", fact_id: fact.fact_id});
      row.append(text, remove);
      return row;
    }));
    el("#fact-empty").hidden = event.facts.length > 0;
    el("#routine-list").replaceChildren(...event.routines.map(name => {
      const row = document.createElement("li"), label = document.createElement("span");
      label.textContent = name;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "Delete routine " + name);
      remove.onclick = () => send("memory", {operation: "delete_routine", name});
      row.append(label, remove);
      return row;
    }));
    el("#routine-empty").hidden = event.routines.length > 0;
  }

  return {
    render,
    refresh: (): boolean => send("privacy", {operation: "status"}),
    togglePause: (): void => change({paused: !(current?.paused ?? false)}),
  };
}
