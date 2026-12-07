import type {CardEvent, WorkspaceSnapshot} from "./ws_client";

type LocalEdit = {task: string; card: string; artifact: string; title: string; body: string};

export class WorkspaceView {
  current?: WorkspaceSnapshot;
  private edits = new Map<string, LocalEdit>();

  disconnect(): void { this.current = undefined; }

  snapshot(next: WorkspaceSnapshot): boolean {
    if (this.current?.epoch === next.epoch && this.current.seq > next.seq) return false;
    this.current = next;
    for (const [key, edit] of this.edits) {
      if (edit.task === next.active && next.cards.some(card =>
        (card.artifact_id ?? card.card_id) === edit.artifact && card.body === edit.body)) this.edits.delete(key);
    }
    return true;
  }

  private key(card: CardEvent): string {
    return this.current?.active + "/" + card.card_id;
  }

  edit(card: CardEvent, body: string): void {
    if (!this.current) return;
    const key = this.key(card);
    if (body === card.body) this.edits.delete(key);
    else this.edits.set(key, {task: this.current.active, card: card.card_id,
      artifact: card.artifact_id ?? card.card_id, title: card.title, body});
  }

  body(card: CardEvent): string {
    const edit = this.edits.get(this.key(card));
    return edit?.card === card.card_id ? edit.body : card.body;
  }

  conflicts(): [string, LocalEdit][] {
    const snapshot = this.current;
    if (!snapshot) return [];
    return [...this.edits].filter(([, edit]) => edit.task === snapshot.active
      && !snapshot.cards.some(card => card.card_id === edit.card));
  }

  discard(key: string): void { this.edits.delete(key); }
}
