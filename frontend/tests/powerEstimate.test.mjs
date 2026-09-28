import assert from "node:assert/strict";
import test from "node:test";
import { estimatePowerSamples } from "../src/powerEstimate.ts";

test("uses the FTP effective for the ride to scale available heart-rate samples", () => {
  const samples = [
    { t: 0, hr: 60 },
    { t: 10, hr: 110 },
    { t: 20, hr: 160 },
  ];
  const estimated = estimatePowerSamples(samples, 244);
  assert.deepEqual(
    estimated.map((sample) => sample.estimated_power_w),
    [0, 122, 244],
  );
  assert.equal(samples[1].estimated_power_w, undefined);
});

test("never replaces a ride with recorded power", () => {
  const samples = [
    { t: 0, hr: 100, power: 0 },
    { t: 10, hr: 150 },
  ];
  assert.equal(estimatePowerSamples(samples, 244), samples);
});

test("does not invent a curve when heart rate is unavailable", () => {
  const samples = [{ t: 0, speed_mps: 8 }];
  assert.equal(estimatePowerSamples(samples, 244), samples);
});
