import { ArrowRight } from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError, get, post, type Me } from "./api";

const TROUBLE: Record<string, string> = {
  cancelled: "Google sign-in was cancelled.", again: "Google sign-in did not work. Please try again.", off: "Google sign-in is not available right now.",
  password: "This email already has a password here. Sign in with your email and password.",
};
const G = () => (
  <svg width="20" height="20" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.500c3.540 0 6.710 1.220 9.210 3.600l6.850-6.850C35.900 2.380 30.470 0 24 0 14.620 0 6.510 5.380 2.560 13.220l7.980 6.190C12.430 13.720 17.740 9.500 24 9.500z" /><path fill="#4285F4" d="M46.980 24.550c0-1.570-.15-3.090-.38-4.550H24v9.020h12.940c-.58 2.960-2.260 5.480-4.780 7.180l7.730 6c4.510-4.180 7.090-10.360 7.090-17.650z" /><path fill="#FBBC05" d="M10.530 28.590c-.48-1.450-.76-2.990-.76-4.590s.27-3.140.76-4.590l-7.980-6.190C.92 16.460 0 20.120 0 24c0 3.880.92 7.540 2.560 10.780l7.970-6.190z" /><path fill="#34A853" d="M24 48c6.480 0 11.930-2.130 15.890-5.810l-7.730-6c-2.150 1.450-4.920 2.300-8.160 2.300-6.260 0-11.570-4.220-13.470-9.910l-7.980 6.190C6.510 42.620 14.620 48 24 48z" /></svg>);

/** The first page. Nobody is stopped here: an account keeps the clinic, and "try it" needs nothing. */
export default function SignIn({ onIn }: { onIn: (m: Me) => void }) {
  const [mode, setMode] = useState<"new" | "back">("new");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(() => TROUBLE[new URLSearchParams(location.search).get("signin") ?? ""] ?? "");
  const [google, setGoogle] = useState(false);
  useEffect(() => {
    if (location.search) history.replaceState(null, "", "/");
    void get<{ google: boolean }>("/v1/ways").then((w) => setGoogle(w.google)).catch(() => undefined);
  }, []);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<Me>) => {
    setBusy(true);
    setError("");
    try { onIn(await fn()); } catch (e) {
      if (e instanceof ApiError && e.code === "TAKEN") setMode("back");
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const turn = (m: "new" | "back") => { setMode(m); setError(""); };

  return (
    <main className="door">
      <section className="pitch">
        <div className="brand"><img src="/icon.svg" alt="" width={44} height={44} /><b>Parcha</b></div>
        <h1>You talk to the patient. The prescription gets written.</h1>
        <p>A voice assistant for a busy Indian OPD. Speak Telugu, Hindi, Tamil, English or a mix. It writes, checks and reads back. You sign.</p>
      </section>
      <section className="sheet entry">
        {google && <><a className="button big" href="/v1/google"><G /> Continue with Google</a><p className="or"><span>or use your email</span></p></>}
        <div className="tabs" role="group" aria-label="New or returning">
          <button type="button" aria-pressed={mode === "new"} onClick={() => turn("new")}>Create account</button>
          <button type="button" aria-pressed={mode === "back"} onClick={() => turn("back")}>Sign in</button>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); void run(() => (mode === "new" ? post<Me>("/v1/signup", { name, email, password }) : post<Me>("/v1/login", { email, password }))); }}>
          {mode === "new" && <label>Your name <input value={name} required maxLength={80} autoComplete="name" placeholder="Dr. …" onChange={(e) => setName(e.target.value)} /></label>}
          <label>Email <input type="email" value={email} required maxLength={200} autoComplete="username" onChange={(e) => setEmail(e.target.value)} /></label>
          <label>Password <input type="password" value={password} required minLength={mode === "new" ? 8 : 1} maxLength={200} autoComplete={mode === "new" ? "new-password" : "current-password"} onChange={(e) => setPassword(e.target.value)} />
            {mode === "new" && <small>At least 8 characters. It cannot be reset in this trial, so keep it safe.</small>}</label>
          {error && <p className="note bad" role="alert">{error}</p>}
          <button className="ink big" disabled={busy}>{mode === "new" ? "Create account" : "Sign in"} <ArrowRight size={18} /></button>
        </form>
        <p className="or"><span>or</span></p>
        <button className="big" disabled={busy} onClick={() => void run(() => post<Me>("/v1/open"))}>Try it without an account</button>
        <p className="trial">This is a trial. Use made-up patients, never real ones.</p>
      </section>
    </main>
  );
}
