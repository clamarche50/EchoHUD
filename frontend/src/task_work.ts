type Send = (operation: string, payload: Record<string, unknown>) => string | undefined;

export function documentControls(send: Send) {
  const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  const form = element<HTMLFormElement>("work-form");
  const action = element<HTMLSelectElement>("work-action");
  const input = element<HTMLTextAreaElement>("work-text");
  const number = element<HTMLInputElement>("work-number");
  const submit = element<HTMLButtonElement>("work-submit");
  const status = element<HTMLElement>("work-status");
  let pending: string | undefined;
  let task = "";
  const labels: Record<string,string> = {
    select: "Full local file paths, one per line. Leave empty to clear the selection.",
    checklist: "Required filenames or literal values, one per line. Place the instructions file first.",
    drafts: "Additional exact phrases to protect, one per line",
    vocabulary: "Speech spellings for this task, one per line. Leave empty to clear.",
    decision: "Decisions to keep with this task, one per line. Leave empty to clear.",
    alias: "Alias for a selected file", meeting: "Next step or meeting note. Leave empty to read the saved note.",
  };
  action.onchange = () => {
    input.value = "";
    const op = action.value;
    element("work-text-label").hidden = !(op in labels);
    element("work-text-title").textContent = labels[op] ?? "";
    element("work-number-label").hidden = !["alias","watch"].includes(op);
    element("work-number-title").textContent = op === "watch" ? "Watch duration in hours" : "File number (0 removes the alias)";
    number.value = op === "watch" ? "24" : "1";
    element("work-announce-label").hidden = op !== "watch";
    element("work-routine-label").hidden = !["routine","forget_routine"].includes(op);
    submit.textContent = op === "select" ? "Use these files" : action.selectedOptions[0].text;
    status.textContent = "";
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (pending) return;
    const op = action.value, value = input.value.trim();
    const lines = value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    pending = send("task_work",{request:{
      action:op, paths:op==="select"?lines:[], lines:["checklist","drafts","vocabulary","decision"].includes(op)?lines:[],
      value:["routine","forget_routine"].includes(op)?element<HTMLSelectElement>("work-routine").value:["meeting","alias"].includes(op)?value:"",
      number:["alias","watch"].includes(op)?Number(number.value):0,
      announce:op === "watch" && element<HTMLInputElement>("work-announce").checked,
    }});
    submit.disabled = !!pending;
    status.textContent = pending ? "Working…" : "Reconnect to continue.";
  };
  return {
    snapshot(id:string, available:boolean) {
      element("task-work").hidden = !available;
      if (id !== task) {
        form.reset(); action.dispatchEvent(new Event("change"));
        pending = undefined; submit.disabled = false; task = id;
      }
    },
    ack(id:string,detail:string) {
      if (!pending || id!==pending) return false;
      pending=undefined; submit.disabled=false; status.textContent=detail; return true;
    },
  };
}
