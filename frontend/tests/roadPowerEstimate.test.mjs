import assert from "node:assert/strict";
import test from "node:test";
import {
  averageEstimatedPower,
  calculatePowerLoad,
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
  assert.equal(
    estimateRoadPowerSamples(stopped, weights)[0].estimated_power_w,
    0,
  );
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

test("anchors power load at 100 points for one hour at FTP", () => {
  const samples = Array.from({ length: 3600 }, (_, t) => ({ t, power: 244 }));
  assert.equal(calculatePowerLoad(samples, 244), 100);
});

test("weights short high-power work above equal low-power work", () => {
  const hard = Array.from({ length: 900 }, (_, t) => ({ t, power: 300 }));
  const easy = Array.from({ length: 3600 }, (_, t) => ({ t, power: 75 }));
  assert.equal(calculatePowerLoad(hard, 244), 37.8);
  assert.equal(calculatePowerLoad(easy, 244), 9.4);
});

test("uses an estimated power curve when measured power is absent", () => {
  const samples = Array.from({ length: 1800 }, (_, t) => ({
    t,
    estimated_power_w: 150,
  }));
  assert.equal(calculatePowerLoad(samples, 244), 18.9);
  assert.equal(calculatePowerLoad(samples, 0), null);
});
