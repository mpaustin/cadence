import assert from "node:assert/strict";
import test from "node:test";
import { detectRepeatedIntervals } from "../src/intervalDetection.ts";

function repeatedRoute(passCount = 4) {
  const samples = [];
  let t = 0;
  let distance_m = 0;
  for (let pass = 0; pass < passCount; pass++) {
    for (let step = 0; step <= 60; step++) {
      samples.push({
        t: t++,
        distance_m,
        latitude: 30,
        longitude: -97 + step * 0.0001,
        grade_pct: 4,
        hr: 150 + pass,
      });
      distance_m += 9.6;
    }
    for (let step = 60; step >= 0; step--) {
      samples.push({
        t: t++,
        distance_m,
        latitude: 30.0005,
        longitude: -97 + step * 0.0001,
        grade_pct: -4,
        hr: 120,
      });
      distance_m += 9.6;
    }
  }
  return samples;
}

test("detects at least three repeated traversals of the same route segment", () => {
  const intervals = detectRepeatedIntervals(repeatedRoute());
  assert.equal(intervals.length, 4);
  assert.ok(intervals.every((interval) => interval.durationS >= 50));
  assert.ok(intervals.every((interval) => interval.distanceM > 500));
  assert.ok(intervals.every((interval) => interval.coordinates.length > 40));
});

test("does not label a single traversal as intervals", () => {
  const samples = Array.from({ length: 100 }, (_, index) => ({
    t: index,
    latitude: 30,
    longitude: -97 + index * 0.0001,
  }));
  assert.deepEqual(detectRepeatedIntervals(samples), []);
});
