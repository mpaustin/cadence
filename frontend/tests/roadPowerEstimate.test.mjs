import assert from "node:assert/strict";
import test from "node:test";
import {
  averageEstimatedPower,
  estimateRoadPowerSamples,
} from "../src/roadPowerEstimate.ts";

const weights = { rider_weight_kg: 93, bike_weight_kg: 11.8 };

test("estimates distinct power for flat, uphill, and downhill road loads", () => {
  const samples = [
    { t: 0, speed_mps: 5, grade_pct: 0, hr: 140 },
    { t: 10, speed_mps: 5, grade_pct: 5, hr: 140 },
    { t: 20, speed_mps: 5, grade_pct: -5, hr: 140 },
  ];
  const estimated = estimateRoadPowerSamples(samples, weights);
  assert.ok(estimated[1].estimated_power_w > estimated[0].estimated_power_w);
  assert.equal(estimated[2].estimated_power_w, 0);
  assert.equal(samples[0].estimated_power_w, undefined);
});

test("speed changes alter the estimate independently of heart rate", () => {
  const samples = [
    { t: 0, speed_mps: 5, grade_pct: 0, hr: 130 },
    { t: 10, speed_mps: 10, grade_pct: 0, hr: 130 },
  ];
  const estimated = estimateRoadPowerSamples(samples, weights);
  assert.ok(estimated[1].estimated_power_w > estimated[0].estimated_power_w);
});

test("retains measured power and zero-watt stops", () => {
  const measured = [
    { t: 0, power: 0, speed_mps: 5, grade_pct: 0 },
    { t: 10, speed_mps: 6, grade_pct: 0 },
  ];
  assert.equal(estimateRoadPowerSamples(measured, weights), measured);
  const stopped = [{ t: 0, speed_mps: 0, hr: 90 }];
  assert.equal(estimateRoadPowerSamples(stopped, weights)[0].estimated_power_w, 0);
});

test("does not invent moving power without grade", () => {
  const samples = [{ t: 0, speed_mps: 8, hr: 150 }];
  assert.equal(
    estimateRoadPowerSamples(samples, weights)[0].estimated_power_w,
    undefined,
  );
});

test("averages available curve samples including zero-watt coasting", () => {
  assert.equal(
    averageEstimatedPower([
      { estimated_power_w: 0 },
      { estimated_power_w: 150 },
      { estimated_power_w: 300 },
      {},
    ]),
    150,
  );
  assert.equal(averageEstimatedPower([{}, {}]), null);
});
