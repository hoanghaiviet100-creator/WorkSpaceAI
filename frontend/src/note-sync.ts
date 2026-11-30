import { removeNote, saveNote, type StoredNote } from "./api";
import type { Workspace } from "./data";

// Serialize writes per notebook. SQLite revisions also detect edits by another tab or device.
export class NoteSync {
  private records = new Map<string, StoredNote>();
  private pending = new Map<string, Workspace | null>();
  private writing = new Map<string, Promise<void>>();
  constructor(rows: StoredNote[]) {
    rows.forEach((row) => this.add(row));
  }
  add(row: StoredNote) {
    this.records.set(row.note.id, row);
  }
  get dirty() {
    return this.pending.size > 0 || this.writing.size > 0;
  }

  async update(notes: Workspace[]) {
    const byId = new Map(notes.map((note) => [note.id, note]));
    for (const [id, row] of this.records) {
      const next = byId.get(id) ?? null;
      if (row.note !== next || this.writing.has(id)) this.pending.set(id, next);
    }
    await Promise.all([...this.pending.keys()].map((id) => this.flush(id)));
  }

  private flush(id: string): Promise<void> {
    const writing = this.writing.get(id);
    if (writing) return writing;
    const run = async () => {
      while (this.pending.has(id)) {
        const note = this.pending.get(id)!;
        const row = this.records.get(id)!;
        if (note === row.note) {
          this.pending.delete(id);
          continue;
        }
        if (note) {
          const { revision } = await saveNote(note, row.revision);
          this.records.set(id, { note, revision });
        } else {
          await removeNote(id, row.revision);
          this.records.delete(id);
        }
        if (this.pending.get(id) === note) this.pending.delete(id);
      }
    };
    const task = run().finally(() => this.writing.delete(id));
    this.writing.set(id, task);
    return task;
  }
}
