import type { Me } from "./api";

export default function Letterhead({ me, onEdit }: { me: Me; onEdit?: () => void }) {
  const p = me.profile;
  if (!p.doctor && onEdit) {
    return <button className="letterhead blank noprint" onClick={onEdit}>Add your name, degree and registration number. They print here on every prescription.</button>;
  }
  return (
    <header className="letterhead">
      <div><b>{p.doctor || "\u00a0"}</b>{p.degree && <span>{p.degree}</span>}{p.reg_no && <span>Reg. No. {p.reg_no}</span>}</div>
      <div><b>{p.clinic}</b>{p.address && <span>{p.address}</span>}{(p.phone || p.hours) && <span>{[p.phone, p.hours].filter(Boolean).join(" · ")}</span>}</div>
    </header>
  );
}
