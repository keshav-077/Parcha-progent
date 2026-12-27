// Unacknowledged audio frames, encrypted at rest in IndexedDB so a dropped connection loses nothing.
export interface FrameRecord {
  key: string; session: string; epoch: number; grant: number; seq: number; start: number; count: number;
  iv: Uint8Array<ArrayBuffer>; data: ArrayBuffer;
}

let dbPromise: Promise<IDBDatabase> | null = null;
let keyPromise: Promise<CryptoKey> | null = null;

function open(): Promise<IDBDatabase> {
  dbPromise ??= new Promise((resolve, reject) => {
    const r = indexedDB.open("scribe", 1);
    r.onupgradeneeded = () => {
      r.result.createObjectStore("frames", { keyPath: "key" });
      r.result.createObjectStore("keys");
    };
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
  return dbPromise;
}

async function tx<T>(store: string, mode: IDBTransactionMode, run: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  return new Promise((resolve, reject) => {
    const t = db.transaction(store, mode);
    const r = run(t.objectStore(store));
    t.oncomplete = () => resolve(r.result);
    t.onerror = () => reject(t.error);
  });
}

function key(): Promise<CryptoKey> {
  keyPromise ??= (async () => {
    const existing = await tx<CryptoKey | undefined>("keys", "readonly", (s) => s.get("audio"));
    if (existing) return existing;
    const made = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    await tx("keys", "readwrite", (s) => s.put(made, "audio"));
    return made;
  })();
  return keyPromise;
}

export async function put(meta: Omit<FrameRecord, "key" | "iv" | "data">, pcm: ArrayBuffer): Promise<void> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await key(), pcm);
  await tx("frames", "readwrite", (s) =>
    s.put({ ...meta, key: `${meta.session}:${meta.epoch}:${meta.seq}`, iv, data }));
}

export const remove = (session: string, epoch: number, seq: number) =>
  tx("frames", "readwrite", (s) => s.delete(`${session}:${epoch}:${seq}`));

export async function pending(session: string): Promise<FrameRecord[]> {
  const all = await tx<FrameRecord[]>("frames", "readonly", (s) => s.getAll());
  return all.filter((f) => f.session === session).sort((a, b) => a.epoch - b.epoch || a.seq - b.seq);
}

export async function read(f: FrameRecord): Promise<ArrayBuffer> {
  return crypto.subtle.decrypt({ name: "AES-GCM", iv: f.iv }, await key(), f.data);
}

/** Destroy anything captured at or after a privacy cutoff, or the whole session. */
export async function purge(session: string, epoch?: number, cutoff?: number): Promise<void> {
  for (const f of await pending(session)) {
    if (epoch === undefined || (f.epoch === epoch && f.start + f.count > (cutoff ?? 0))) {
      await remove(session, f.epoch, f.seq);
    }
  }
}
