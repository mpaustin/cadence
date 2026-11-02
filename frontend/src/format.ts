export function formatElevationGain(meters: number | null): string {
  if (meters == null) return "—";
  const feet = Math.round(meters * 3.28084);
  return feet === 0 ? "—" : `${feet.toLocaleString()} ft`;
}

export function formatMovingTime(seconds: number | null): string {
  if (seconds == null) return "—";
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remaining = total % 60;
  return `${hours}:${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}`;
}
