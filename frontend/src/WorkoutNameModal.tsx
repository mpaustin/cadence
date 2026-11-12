import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Session } from "@supabase/supabase-js";
import { api } from "./api";

export default function WorkoutNameModal({
  session,
  workoutId,
  name,
  onClose,
  onSaved,
}: {
  session: Session;
  workoutId: string;
  name: string;
  onClose: () => void;
  onSaved: (name: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [value, setValue] = useState(name);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = value.trim();
    if (!trimmed || trimmed.length > 200) {
      setError("Enter a workout name between 1 and 200 characters.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const saved = await api<{ id: string; name: string }>(
        `/api/workouts/${workoutId}/name`,
        session.access_token,
        { method: "POST", body: { name: trimmed } },
      );
      onSaved(saved.name);
      dialog.current?.close();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not save workout name.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className="ftp-dialog"
      aria-labelledby="workout-name-title"
      onClose={onClose}
      onCancel={(event) => {
        if (saving) event.preventDefault();
      }}
    >
      <div className="ftp-dialog-head">
        <h2 id="workout-name-title">Edit workout name</h2>
        <button
          type="button"
          className="ftp-close"
          disabled={saving}
          aria-label="Close edit workout name"
          onClick={() => dialog.current?.close()}
        >
          ×
        </button>
      </div>
      <form onSubmit={(event) => void save(event)}>
        <div className="ftp-fields workout-name-fields">
          <label>
            Workout name
            <input
              autoFocus
              required
              maxLength={200}
              value={value}
              disabled={saving}
              onChange={(event) => setValue(event.target.value)}
            />
          </label>
        </div>
        {error && (
          <p className="error-box" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="ftp-save" disabled={saving}>
          {saving ? "Saving…" : "Save name"}
        </button>
      </form>
    </dialog>
  );
}
