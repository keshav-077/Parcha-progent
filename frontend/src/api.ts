export type By = "heard" | "doctor" | "last_visit";
export interface Item { id: string; text: string; lines: number[]; by: By; held?: boolean; added?: boolean; quiet?: boolean; reaction?: string }
export interface Vital { name: string; value: string; unit: string; lines: number[]; by: By; held?: boolean; added?: boolean }
export interface Medicine {
  id: string; name: string; generic: string; form: string; strength: string; dose: string; frequency: string; pattern: string;
  food: string; duration: string; note: string; action: "new" | "continue" | "change" | "stop"; heard: string; lines: number[]; by: By; held?: boolean; added?: boolean;
}
export interface Rx {
  complaints: Item[]; history: Item[]; allergies: Item[]; allergy_status: "known" | "none" | "not_asked"; vitals: Vital[];
  findings: Item[]; diagnosis: Item[]; medicines: Medicine[]; tests: Item[]; advice: Item[];
  follow_up: { text: string; date: string; lines: number[]; by: By }; language: string;
}
export type ListName = "complaints" | "history" | "findings" | "diagnosis" | "tests" | "advice";
export interface Choice { label: string; drop: string[]; keep: string[] }
export interface Check { id: string; level: "must" | "look"; target: string; field: string; message: string; lines: number[]; choices: Choice[]; can_confirm: boolean }
export interface Line { n: number; speaker: string; role: string; text: string; start: number | null; end: number | null; left_out: string }
export interface Patient { id: string; name: string; age: number | null; sex: string; phone: string; no_recording?: boolean }
export type State = "waiting" | "recording" | "paused" | "working" | "ready" | "failed" | "signed";
export interface Row { id: string; token: number; state: State; patient: Patient; signed_at: number | null; ready_at?: number | null; created_at: number }
export interface Visit extends Row {
  error: string | null; version: number; checking: boolean; source: string; epoch: number; step: string | null;
  rx: Rx | null; ok: string[]; checks: Check[]; lines: Line[]; worries: Item[]; second_look?: string; two_patients?: boolean; lost?: number; pauses?: number;
  last: { date: string; rx: Rx } | null; has_audio?: boolean; signed_number?: number;
  filled?: string[]; added?: number; late?: number; grew?: string[];
}
export type Spoken = Partial<Pick<Patient, "name" | "age" | "sex" | "phone">>;
export interface Command { action: "start" | "next" | "finish" | "private" | "none"; heard: string; patient: Spoken; busy?: boolean }
export interface Profile {
  doctor: string; degree: string; reg_no: string; clinic: string; address: string; phone: string; hours: string;
  capitals: boolean; print_patient_copy: boolean;
}
export interface Me { id: string; toured: boolean; profile: Profile; email: string | null; languages: Record<string, string> }
export interface Known { name: string; generic: string; strengths: string[] }
export interface Copy {
  language: string; label: string; translated: boolean; words: Record<string, string>; message: string; follow_up: string; date: string;
  medicines: { title: string; generic: string; slots: Record<string, string>; how: string; days: string; note: string; stop: boolean }[];
  tests: string[]; advice: string[];
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public checks: string[] = []) { super(message); }
}

/** During the tour the app is shown an example instead of asking the server. */
export const pretend: { current: ((method: string, url: string) => unknown) | null } = { current: null };

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  if (pretend.current) return pretend.current(method, url) as T;
  const headers: Record<string, string> = { "x-parcha": "1" };
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers["content-type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let response: Response;
  try {
    response = await fetch(url, { method, headers, body: payload });
  } catch {
    throw new ApiError(0, "OFFLINE", "No connection. Your work is safe; try again when the internet is back.");
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new ApiError(response.status, data.code ?? "ERROR", data.message ?? "Something went wrong. Please try again.", data.checks);
  }
  return response.json();
}
export const get = <T>(url: string) => request<T>("GET", url);
export const post = <T>(url: string, body?: unknown) => request<T>("POST", url, body);
export const put = <T>(url: string, body?: unknown) => request<T>("PUT", url, body);
export const del = <T>(url: string) => request<T>("DELETE", url);

export const about = (p: Patient) => [p.age === null ? "" : `${p.age} y`, { M: "Male", F: "Female", O: "Other" }[p.sex] ?? ""].filter(Boolean).join(", ");
export const walkIn = (p: Patient) => p.name.startsWith("Walk-in");
export const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
export const niceDate = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
