type RoadSample = {
  t: number;
  speed_mps?: number;
  grade_pct?: number;
  power?: number;
};

export type RoadPowerSettings = {
  rider_weight_kg: number;
  bike_weight_kg: number;
};

export function averageEstimatedPower(
  samples: { estimated_power_w?: number }[],
): number | null {
  let total = 0;
  let count = 0;
  for (const sample of samples) {
    const watts = sample.estimated_power_w;
    if (watts != null && Number.isFinite(watts)) {
      total += watts;
      count++;
    }
  }
  return count ? Math.round(total / count) : null;
}

type PowerLoadSample = {
  t: number;
  power?: number;
  estimated_power_w?: number;
};

/**
 * Duration-weighted intensity with a 30-second rolling power average.
 * One hour at FTP is 100% power load.
 */
export function calculatePowerLoad(
  samples: PowerLoadSample[],
  ftpWatts: number,
): number | null {
  if (!Number.isFinite(ftpWatts) || ftpWatts <= 0 || samples.length < 2)
    return null;

  const powers = samples.map((sample) => {
    const value =
      sample.power != null ? sample.power : sample.estimated_power_w;
    return value != null && Number.isFinite(value) && value >= 0 ? value : null;
  });
  const intervals = samples
    .slice(1)
    .map((sample, index) => sample.t - samples[index].t)
    .filter((seconds) => seconds > 0 && seconds <= 30)
    .sort((a, b) => a - b);
  if (!intervals.length) return null;
  const typicalInterval = intervals[Math.floor(intervals.length / 2)];

  let score = 0;
  let scoredSeconds = 0;
  let windowStart = 0;
  let windowTotal = 0;
  let windowCount = 0;

  for (let index = 0; index < samples.length; index++) {
    const watts = powers[index];
    if (watts != null) {
      windowTotal += watts;
      windowCount++;
    }
    while (
      windowStart < index &&
      samples[index].t - samples[windowStart].t > 30
    ) {
      const expired = powers[windowStart];
      if (expired != null) {
        windowTotal -= expired;
        windowCount--;
      }
      windowStart++;
    }

    const seconds =
      index + 1 < samples.length
        ? samples[index + 1].t - samples[index].t
        : typicalInterval;
    if (
      windowCount === 0 ||
      !Number.isFinite(seconds) ||
      seconds <= 0 ||
      seconds > 30
    )
      continue;

    const rollingPower = windowTotal / windowCount;
    score += (rollingPower / ftpWatts) ** 2 * (seconds / 3600) * 100;
    scoredSeconds += seconds;
  }

  return scoredSeconds ? Math.round(score * 10) / 10 : null;
}

const GRAVITY = 9.80665;
const AIR_DENSITY = 1.2;
const DRAG_AREA = 0.32;
const ROLLING_RESISTANCE = 0.005;
const DRIVETRAIN_EFFICIENCY = 0.975;

/** Road-load power in still air, assuming solo riding on paved roads. */
export function estimateRoadPowerSamples<T extends RoadSample>(
  samples: T[],
  settings: RoadPowerSettings,
): (T & { estimated_power_w?: number })[] {
  const mass = settings.rider_weight_kg + settings.bike_weight_kg;
  if (
    !Number.isFinite(mass) ||
    settings.rider_weight_kg <= 0 ||
    settings.bike_weight_kg <= 0 ||
    samples.some(
      (sample) => sample.power != null && Number.isFinite(sample.power),
    )
  )
    return samples;

  const speeds = samples.map((sample, index) => {
    if (!Number.isFinite(sample.t)) return null;
    let sum = 0;
    let count = 0;
    for (let offset = -2; offset <= 2; offset++) {
      const neighbor = samples[index + offset];
      if (
        neighbor &&
        Math.abs(neighbor.t - sample.t) <= 3 &&
        neighbor.speed_mps != null &&
        Number.isFinite(neighbor.speed_mps) &&
        neighbor.speed_mps >= 0
      ) {
        sum += neighbor.speed_mps;
        count++;
      }
    }
    return count ? sum / count : null;
  });

  const raw: (T & { estimated_power_w?: number })[] = samples.map(
    (sample, index) => {
      const speed = speeds[index];
      const grade = sample.grade_pct;
      if (speed != null && speed < 0.5)
        return { ...sample, estimated_power_w: 0 };
      if (
        speed == null ||
        grade == null ||
        !Number.isFinite(grade) ||
        Math.abs(grade) > 30
      )
        return sample;

      let before = index;
      let after = index;
      while (before > 0 && sample.t - samples[before].t < 5) before--;
      while (after < samples.length - 1 && samples[after].t - sample.t < 5)
        after++;
      const elapsed = samples[after].t - samples[before].t;
      const acceleration =
        elapsed >= 4 &&
        elapsed <= 30 &&
        speeds[before] != null &&
        speeds[after] != null
          ? Math.max(
              -0.75,
              Math.min(0.75, (speeds[after]! - speeds[before]!) / elapsed),
            )
          : 0;

      const slope = Math.atan(grade / 100);
      const gravityForce = mass * GRAVITY * Math.sin(slope);
      const rollingForce =
        mass * GRAVITY * ROLLING_RESISTANCE * Math.cos(slope);
      const airForce = 0.5 * AIR_DENSITY * DRAG_AREA * speed * speed;
      const accelerationForce = mass * acceleration;
      const watts = Math.max(
        0,
        (speed * (gravityForce + rollingForce + airForce + accelerationForce)) /
          DRIVETRAIN_EFFICIENCY,
      );
      return { ...sample, estimated_power_w: Math.round(watts) };
    },
  );

  // Elevation and GPS speed noise can create implausible one-second spikes.
  return raw.map((sample, index) => {
    if (sample.estimated_power_w == null || (speeds[index] ?? 0) < 0.5)
      return sample;
    let total = 0;
    let count = 0;
    for (let offset = -5; offset <= 5; offset++) {
      const neighbor = raw[index + offset];
      if (
        neighbor?.estimated_power_w != null &&
        Math.abs(neighbor.t - sample.t) <= 6
      ) {
        total += neighbor.estimated_power_w;
        count++;
      }
    }
    return { ...sample, estimated_power_w: Math.round(total / count) };
  });
}
