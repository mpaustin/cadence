import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Session } from "@supabase/supabase-js";
import { api } from "./api";

export type FtpRecord = {
  effective_date: string;
  ftp_watts: number;
  recorded_at: string;
};

function localDate() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

function displayDate(date: string) {
  return new Date(`${date}T12:00:00`).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export default function FtpModal({
  session,
  records,
  onClose,
  onSaved,
}: {
  session: Session;
  records: FtpRecord[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [effectiveDate, setEffectiveDate] = useState(localDate);
  const [watts, setWatts] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (dialogRef.current && !dialogRef.current.open)
      dialogRef.current.showModal();
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const ftpWatts = Number(watts);
    if (!Number.isInteger(ftpWatts) || ftpWatts < 1 || ftpWatts > 2000) {
      setError("Enter an FTP between 1 and 2000 W.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      await api<FtpRecord>("/api/ftp", session.access_token, {
        method: "POST",
        body: { effective_date: effectiveDate, ftp_watts: ftpWatts },
      });
      await onSaved();
      dialogRef.current?.close();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save FTP.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      className="ftp-dialog"
      ref={dialogRef}
      onClose={onClose}
      aria-labelledby="ftp-title"
    >
      <div className="ftp-dialog-head">
        <h2 id="ftp-title">FTP history</h2>
        <button
          type="button"
          className="ftp-close"
          onClick={() => dialogRef.current?.close()}
          aria-label="Close FTP history"
        >
          ×
        </button>
      </div>
      <form onSubmit={(event) => void save(event)}>
        <div className="ftp-fields">
          <label>
            Effective date
            <input
              type="date"
              required
              value={effectiveDate}
              onChange={(event) => setEffectiveDate(event.target.value)}
            />
          </label>
          <label>
            FTP (watts)
            <input
              type="number"
              min="1"
              max="2000"
              step="1"
              required
              value={watts}
              onChange={(event) => setWatts(event.target.value)}
              placeholder="244"
            />
          </label>
        </div>
        {error && (
          <p className="error-box" role="alert">
            {error}
          </p>
        )}
        <button className="ftp-save" type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save FTP"}
        </button>
      </form>
      {records.length > 0 && (
        <div className="ftp-history">
          <h3>History</h3>
          <ul>
            {records.map((record) => (
              <li key={record.effective_date}>
                <span>{displayDate(record.effective_date)}</span>
                <strong>{record.ftp_watts} W</strong>
                <button
                  type="button"
                  onClick={() => {
                    setEffectiveDate(record.effective_date);
                    setWatts(String(record.ftp_watts));
                    setError("");
                  }}
                >
                  Edit
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </dialog>
  );
}
