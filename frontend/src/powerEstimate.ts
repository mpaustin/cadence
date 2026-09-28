type HeartRateSample = {
  hr?: number;
  power?: number;
};

const RESTING_HR_BPM = 60;
const MIN_REFERENCE_HR_BPM = 160;

export function estimatePowerSamples<T extends HeartRateSample>(
  samples: T[],
  ftpWatts: number,
): (T & { estimated_power_w?: number })[] {
  if (!Number.isFinite(ftpWatts) || ftpWatts <= 0) return samples;
  if (
    samples.some(
      (sample) => sample.power != null && Number.isFinite(sample.power),
    )
  )
    return samples;

  const heartRates = samples
    .map((sample) => sample.hr)
    .filter(
      (hr): hr is number =>
        hr != null && Number.isFinite(hr) && hr >= 30 && hr <= 230,
    )
    .sort((a, b) => a - b);
  if (!heartRates.length) return samples;

  const referenceHr = Math.max(
    MIN_REFERENCE_HR_BPM,
    heartRates[Math.floor((heartRates.length - 1) * 0.9)],
  );
  return samples.map((sample) => {
    const hr = sample.hr;
    if (hr == null || !Number.isFinite(hr) || hr < 30 || hr > 230)
      return sample;
    const intensity = Math.max(
      0,
      Math.min(1.5, (hr - RESTING_HR_BPM) / (referenceHr - RESTING_HR_BPM)),
    );
    return { ...sample, estimated_power_w: Math.round(ftpWatts * intensity) };
  });
}
