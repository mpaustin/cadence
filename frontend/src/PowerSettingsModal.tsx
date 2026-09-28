import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Session } from "@supabase/supabase-js";
import { api } from "./api";
import type { RoadPowerSettings } from "./roadPowerEstimate";

export type WorkoutPowerSettings = RoadPowerSettings & { updated_at: string };

const POUNDS_PER_KG = 2.2046226218;

export default function PowerSettingsModal({
  session,
  workoutId,
  settings,
  onClose,
  onSaved,
}: {
  session: Session;
  workoutId: string;
  settings: WorkoutPowerSettings | null;
  onClose: () => void;
  onSaved: (settings: WorkoutPowerSettings) => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [riderLbs, setRiderLbs] = useState(
    settings ? (settings.rider_weight_kg * POUNDS_PER_KG).toFixed(1) : "",
  );
  const [bikeLbs, setBikeLbs] = useState(
    settings ? (settings.bike_weight_kg * POUNDS_PER_KG).toFixed(1) : "",
  );
  const [useForFuture, setUseForFuture] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (dialogRef.current && !dialogRef.current.open)
      dialogRef.current.showModal();
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const riderKg = Number(riderLbs) / POUNDS_PER_KG;
    const bikeKg = Number(bikeLbs) / POUNDS_PER_KG;
    if (riderKg < 20 || riderKg > 300 || bikeKg < 3 || bikeKg > 80) {
      setError("Enter a valid rider and bike weight.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const saved = await api<WorkoutPowerSettings>(
        `/api/workouts/${workoutId}/power-settings`,
        session.access_token,
        {
          method: "POST",
          body: {
            rider_weight_kg: Number(riderKg.toFixed(2)),
            bike_weight_kg: Number(bikeKg.toFixed(2)),
            use_for_future: useForFuture,
          },
        },
      );
      onSaved(saved);
      dialogRef.current?.close();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not save weights.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      className="ftp-dialog power-dialog"
      ref={dialogRef}
      onClose={onClose}
      aria-labelledby="power-settings-title"
    >
      <div className="ftp-dialog-head">
        <h2 id="power-settings-title">Ride power settings</h2>
        <button
          type="button"
          className="ftp-close"
          onClick={() => dialogRef.current?.close()}
          aria-label="Close ride power settings"
        >
          ×
        </button>
      </div>
      <form onSubmit={(event) => void save(event)}>
        <div className="ftp-fields">
          <label>
            Rider weight (lb)
            <input
              type="number"
              min="44"
              max="661"
              step="0.1"
              required
              value={riderLbs}
              onChange={(event) => setRiderLbs(event.target.value)}
            />
          </label>
          <label>
            Bike weight (lb)
            <input
              type="number"
              min="6.6"
              max="176"
              step="0.1"
              required
              value={bikeLbs}
              onChange={(event) => setBikeLbs(event.target.value)}
            />
          </label>
        </div>
        <label className="power-future-option">
          <input
            type="checkbox"
            checked={useForFuture}
            onChange={(event) => setUseForFuture(event.target.checked)}
          />
          Use these weights for future rides
        </label>
        <p className="estimate-note">Other rides keep their saved weights.</p>
        {error && (
          <p className="error-box" role="alert">
            {error}
          </p>
        )}
        <button className="ftp-save" type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save ride weights"}
        </button>
      </form>
    </dialog>
  );
}
