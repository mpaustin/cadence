// Run with TZ=America/Chicago. Uses the unchanged browser implementation.
import fs from "node:fs";
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import {
  averageEstimatedPower,
  calculatePowerLoad,
  estimateRoadPowerSamples,
} from "../src/roadPowerEstimate.ts";

export function browserPower(samples, settings, ftp, summaryPower = null) {
  const measured = samples.some(
    (s) => s.power != null && Number.isFinite(s.power),
  );
  const curve =
    !measured && settings
      ? estimateRoadPowerSamples(samples, settings)
      : samples;
  return {
    power_load: ftp ? calculatePowerLoad(curve, ftp) : null,
    power_load_estimated:
      !measured &&
      curve.some(
        (s) =>
          s.estimated_power_w != null && Number.isFinite(s.estimated_power_w),
      ),
    avg_estimated_power_w:
      summaryPower == null && settings ? averageEstimatedPower(curve) : null,
    power_calculation_version: 1,
  };
}

export function baseline(snapshot) {
  const results = snapshot.workouts.map((w) => {
    const day = new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Chicago",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date(w.started_at));
    const ftp = snapshot.ftp
      .filter((f) => f.user_id === w.user_id && f.effective_date <= day)
      .sort((a, b) => b.effective_date.localeCompare(a.effective_date))[0];
    return {
      id: w.id,
      ...browserPower(
        snapshot.streams.find((s) => s.workout_id === w.id)?.samples ?? [],
        snapshot.settings.find((s) => s.workout_id === w.id),
        ftp?.ftp_watts,
        w.avg_power_w,
      ),
    };
  });
  return results;
}

export function weeks(snapshot, results) {
  // Same local Monday boundaries, rounding, ordered summation and 200-item
  // endpoint limit as App.tsx and /api/weekly-effort-source.
  const startOfWeek = (value) => {
    const d = new Date(value);
    d.setHours(0, 0, 0, 0);
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
    return d;
  };
  const current = startOfWeek(snapshot.captured_at);
  const weeks = Array.from({ length: 12 }, (_, i) => {
    const d = new Date(current);
    d.setDate(d.getDate() - (11 - i) * 7);
    return {
      start: d.toLocaleDateString("en-CA"),
      timestamp: d.getTime(),
      before: 0,
      rides: 0,
    };
  });
  const users = [...new Set(snapshot.workouts.map((w) => w.user_id))];
  assert.equal(
    users.length,
    1,
    "Weekly audit must not aggregate different users",
  );
  for (const w of snapshot.workouts
    .filter((w) => new Date(w.started_at).getTime() >= weeks[0].timestamp)
    .slice(0, 200)) {
    const i = Math.round(
      (startOfWeek(w.started_at).getTime() - weeks[0].timestamp) / 604800000,
    );
    if (i < 0 || i >= 12) continue;
    const load = results.find((r) => r.id === w.id)?.power_load;
    if (load != null && Number.isFinite(load)) weeks[i].before += load;
    weeks[i].rides++;
  }
  return weeks;
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  assert.equal(process.env.TZ, "America/Chicago");
  const snapshot = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const results = baseline(snapshot);
  const report = { results, weeks: weeks(snapshot, results) };
  if (process.argv[4]) {
    const after = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
    const fields = [
      "power_load",
      "power_load_estimated",
      "avg_estimated_power_w",
      "power_calculation_version",
    ];
    const stored = after.workouts.map((w) =>
      Object.fromEntries(["id", ...fields].map((k) => [k, w[k]])),
    );
    const ordered = (rows) =>
      [...rows].sort((a, b) =>
        JSON.stringify(a.id ?? a.workout_id ?? a.user_id).localeCompare(
          JSON.stringify(b.id ?? b.workout_id ?? b.user_id),
        ),
      );
    for (const key of ["workouts", "streams", "ftp", "settings", "profiles"]) {
      const rows =
        key === "workouts"
          ? after[key].map((w) =>
              Object.fromEntries(
                Object.entries(w).filter(([k]) => !fields.includes(k)),
              ),
            )
          : after[key];
      assert.deepEqual(
        ordered(rows),
        ordered(snapshot[key]),
        `Original inputs changed: ${key}`,
      );
    }
    assert.deepEqual(
      ordered(stored),
      ordered(results),
      "Stored calculation differs from browser TypeScript",
    );
    const actualWeeks = weeks(snapshot, stored);
    assert.deepEqual(actualWeeks, report.weeks, "Weekly totals differ");
    report.weeks = report.weeks.map((w, i) => ({
      ...w,
      after: actualWeeks[i].before,
    }));
    console.log(
      `Exact parity and unchanged inputs verified for ${results.length} workouts and all 12 weeks`,
    );
  }
  fs.writeFileSync(process.argv[3], JSON.stringify(report));
  console.log(`Browser baseline captured for ${results.length} workouts`);
}
