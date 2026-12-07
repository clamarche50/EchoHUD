import type {BookmarkDraft, BookmarkInfo, WorkspaceSnapshot} from "./ws_client";

export function bookmarkControls(
  find: <T extends HTMLElement>(selector: string) => T,
  send: (op:string, payload:Record<string,unknown>) => string | undefined,
) {
  const panel = find<HTMLDetailsElement>("#bookmarks"), list = find<HTMLSelectElement>("#bookmark-list");
  const name = find<HTMLInputElement>("#bookmark-name"), next = find<HTMLInputElement>("#bookmark-next");
  const notes = find<HTMLTextAreaElement>("#bookmark-notes"), resources = find<HTMLTextAreaElement>("#bookmark-resources");
  const status = find("#bookmark-status"), remove = find<HTMLButtonElement>("#delete-bookmark");
  const form = find<HTMLFormElement>("#bookmark-form");
  let items: BookmarkInfo[] = [], task = "", deleting = "", key = "", revision = 0;
  const forms = new Map<string, {key:string; revision:number; draft:BookmarkDraft}>();
  const pending = new Map<string, {op:string; target:string; task:string}>();
  function read(): BookmarkDraft {
    return {title:name.value.trim(), next_step:next.value.trim(), notes:notes.value,
      resources:resources.value.split(/\r?\n/).map(s => s.trim()).filter(Boolean)};
  }
  function fill(draft?: BookmarkDraft): void {
    name.value = draft?.title ?? "";
    next.value = draft?.next_step ?? "";
    notes.value = draft?.notes ?? "";
    resources.value = draft?.resources.join("\n") ?? "";
  }
  function selected(): BookmarkInfo | undefined { return items.find(b => b.bookmark_id === list.value); }
  function buttons(): void {
    const b = selected();
    find<HTMLButtonElement>("#resume-bookmark").disabled = !b;
    find<HTMLButtonElement>("#edit-bookmark").disabled = !b?.draft;
    remove.disabled = !b?.draft;
    deleting = "";
    remove.textContent = "Delete";
  }
  function issue(op:string, data:Record<string,unknown>): void {
    if (pending.size) return;
    const id = send(op, data);
    if (id) pending.set(id, {op, target:String(data.bookmark_id || id), task});
  }
  list.onchange = buttons;
  find("#resume-bookmark").onclick = () => {
    const b = selected();
    if (b) issue("resume_bookmark", {bookmark_id:b.bookmark_id,revision:b.revision});
  };
  find("#edit-bookmark").onclick = () => {
    const b = selected();
    if (!b?.draft) return;
    key = b.bookmark_id; revision = b.revision; fill(b.draft); name.focus();
  };
  remove.onclick = () => {
    const b = selected();
    if (!b?.draft) return;
    if (deleting !== b.bookmark_id) {
      deleting = b.bookmark_id; remove.textContent = "Confirm delete"; return;
    }
    issue("delete_bookmark", {bookmark_id:b.bookmark_id,revision:b.revision});
    buttons();
  };
  form.onsubmit = e => {
    e.preventDefault();
    issue("save_bookmark",{bookmark_id:key, revision, draft:read()});
  };
  find("#new-bookmark").onclick = () => { key = ""; revision = 0; fill(); };
  return {
    edit(id: string) {
      panel.open = true;
      if (id !== "new") {
        const row = items.find(item => item.bookmark_id===id && item.task_id===task);
        if (row?.draft) {
          key = id; revision = row.revision; list.value = id; fill(row.draft); buttons();
        }
      }
      name.focus();
    },
    snapshot(value: WorkspaceSnapshot) {
      panel.hidden = !value.bookmarks;
      if (task !== value.active) {
        if (task) forms.set(task, {key, revision, draft:read()});
        task = value.active;
        const previous = forms.get(task);
        key = previous?.key ?? ""; revision = previous?.revision ?? 0; fill(previous?.draft);
      }
      items = value.bookmarks ?? [];
      const old = list.value;
      list.replaceChildren(new Option("Choose bookmark",""), ...items.map(b => new Option(
        b.title + " · " + (value.tasks.find(t => t.task_id === b.task_id)?.title ?? ""),b.bookmark_id)));
      list.value = items.some(b => b.bookmark_id === old) ? old : "";
      buttons();
    },
    ack(id:string, accepted:boolean, detail:string) {
      const request = pending.get(id);
      if (!request) return;
      pending.delete(id);
      status.textContent = detail || (accepted ? "Bookmark updated." : "Review the bookmark and try again.");
      if (accepted && request.op === "delete_bookmark") {
        if (forms.get(request.task)?.key === request.target) forms.delete(request.task);
        if (key === request.target) { key = ""; revision = 0; fill(); }
      }
      if (accepted && request.op === "save_bookmark" && request.task === task) {
        const item = items.find(b => b.bookmark_id === request.target);
        if (item) {
          key = item.bookmark_id; revision = item.revision; list.value = key; buttons();
        }
      }
    },
    offline() { pending.clear(); panel.hidden = true; },
    addFile(path:string) {
      const chosen = new Set(read().resources);
      chosen.add(path); resources.value = [...chosen].join("\n");
      panel.open = true;
      name.focus();
    },
  };
}
