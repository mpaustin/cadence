import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Session } from "@supabase/supabase-js";
import { api } from "./api";
import type { RoadPowerSettings } from "./roadPowerEstimate";

export type PowerProfile = RoadPowerSettings & { updated_at: string };

const POUNDS_PER_KG = 2.2046226218;

export default function PowerSettingsModal({
  session,
  profile,
  onClose,
  onSaved,
}: {
  session: Session;
  profile: PowerProfile | null;
  onClose: () => void;
  onSaved: (profile: PowerProfile) => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [riderLbs, setRiderLbs] = useState(
    profile ? (profile.rider_weight_kg * POUNDS_PER_KG).toFixed(1) : "",
  );
  const [bikeLbs, setBikeLbs] = useState(
    profile ? (profile.bike_weight_kg * POUNDS_PER_KG).toFixed(1) : "",
  );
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
      const saved = await api<PowerProfile>(
        "/api/power-profile",
        session.access_token,
        {
          method: "POST",
          body: {
            rider_weight_kg: Number(riderKg.toFixed(2)),
            bike_weight_kg: Number(bikeKg.toFixed(2)),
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
        <h2 id="power-settings-title">Power estimate settings</h2>
        <button
          type="button"
          className="ftp-close"
          onClick={() => dialogRef.current?.close()}
          aria-label="Close power estimate settings"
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
        <p className="estimate-note">
          Used for the road-load estimate on rides without measured power.
        </p>
        {error && (
          <p className="error-box" role="alert">
            {error}
          </p>
        )}
        <button className="ftp-save" type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save weights"}
        </button>
      </form>
    </dialog>
  );
}
