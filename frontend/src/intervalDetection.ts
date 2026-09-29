export type IntervalSample = {
  t: number;
  latitude?: number;
  longitude?: number;
  distance_m?: number;
  grade_pct?: number;
  hr?: number;
};

export type DetectedInterval = {
  startT: number;
  endT: number;
  durationS: number;
  distanceM: number | null;
  avgGradePct: number | null;
  avgHeartRateBpm: number | null;
  coordinates: [number, number][];
};

type RoutePoint = {
  sample: IntervalSample;
  sampleIndex: number;
  x: number;
  y: number;
  cellX: number;
  cellY: number;
  direction: number;
};

type Visit = {
  startRouteIndex: number;
  endRouteIndex: number;
  startT: number;
  endT: number;
};

type Candidate = {
  point: RoutePoint;
  visits: Visit[];
};

const CELL_SIZE_M = 30;
const DIRECTION_BINS = 8;
const VISIT_GAP_S = 20;
const MIN_PASSES = 3;
const MIN_SEGMENT_M = 250;
const MIN_INTERVAL_S = 30;
const MAX_INTERVAL_S = 600;

function finite(value: number | undefined): value is number {
  return value != null && Number.isFinite(value);
}

function average(values: number[]) {
  return values.length
    ? values.reduce((sum, value) => sum + value, 0) / values.length
    : null;
}

function median(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2
    ? sorted[middle]
    : (sorted[middle - 1] + sorted[middle]) / 2;
}

export function detectRepeatedIntervals(
  samples: IntervalSample[],
): DetectedInterval[] {
  const located = samples
    .map((sample, sampleIndex) => ({ sample, sampleIndex }))
    .filter(
      ({ sample }) =>
        Number.isFinite(sample.t) &&
        finite(sample.latitude) &&
        finite(sample.longitude) &&
        Math.abs(sample.latitude) <= 90 &&
        Math.abs(sample.longitude) <= 180,
    );
  if (located.length < 2) return [];

  const meanLatitude =
    located.reduce((sum, point) => sum + point.sample.latitude!, 0) /
    located.length;
  const longitudeScale = 111_320 * Math.cos((meanLatitude * Math.PI) / 180);
  const latitudeScale = 110_540;
  const projected = located.map(({ sample, sampleIndex }) => ({
    sample,
    sampleIndex,
    x: sample.longitude! * longitudeScale,
    y: sample.latitude! * latitudeScale,
  }));
  const route: RoutePoint[] = projected.map((point, index) => {
    const before = projected[Math.max(0, index - 4)];
    const after = projected[Math.min(projected.length - 1, index + 4)];
    const angle = Math.atan2(after.y - before.y, after.x - before.x);
    const direction =
      Math.round(((angle + Math.PI) / (Math.PI * 2)) * DIRECTION_BINS) %
      DIRECTION_BINS;
    return {
      ...point,
      cellX: Math.round(point.x / CELL_SIZE_M),
      cellY: Math.round(point.y / CELL_SIZE_M),
      direction,
    };
  });

  const visitsByCell = new Map<string, Visit[]>();
  const pointByCell = new Map<string, RoutePoint>();
  route.forEach((point, routeIndex) => {
    const key = `${point.cellX}:${point.cellY}:${point.direction}`;
    const visits = visitsByCell.get(key) ?? [];
    const last = visits.at(-1);
    if (!last || point.sample.t - last.endT > VISIT_GAP_S) {
      visits.push({
        startRouteIndex: routeIndex,
        endRouteIndex: routeIndex,
        startT: point.sample.t,
        endT: point.sample.t,
      });
    } else {
      last.endRouteIndex = routeIndex;
      last.endT = point.sample.t;
    }
    visitsByCell.set(key, visits);
    pointByCell.set(key, point);
  });

  const candidates: Candidate[] = [...visitsByCell.entries()]
    .filter(([, visits]) => visits.length >= MIN_PASSES)
    .map(([key, visits]) => ({ point: pointByCell.get(key)!, visits }))
    .sort((a, b) => b.visits.length - a.visits.length)
    .slice(0, 300);

  let best: { starts: Visit[]; ends: Visit[]; score: number } | undefined;
  for (const start of candidates) {
    for (const end of candidates) {
      if (start === end || start.visits.length !== end.visits.length) continue;
      const segmentDistance = Math.hypot(
        start.point.x - end.point.x,
        start.point.y - end.point.y,
      );
      if (segmentDistance < MIN_SEGMENT_M) continue;
      const durations = start.visits.map((visit, index) => {
        const startT = (visit.startT + visit.endT) / 2;
        const endVisit = end.visits[index];
        return (endVisit.startT + endVisit.endT) / 2 - startT;
      });
      if (
        durations.some(
          (duration) => duration < MIN_INTERVAL_S || duration > MAX_INTERVAL_S,
        )
      )
        continue;
      const typicalDuration = median(durations);
      const variation =
        Math.sqrt(
          durations.reduce(
            (sum, duration) => sum + (duration - typicalDuration) ** 2,
            0,
          ) / durations.length,
        ) / typicalDuration;
      if (variation > 0.45) continue;
      const score =
        (segmentDistance * durations.length) / Math.max(1, 1 + variation);
      if (!best || score > best.score)
        best = {
          starts: start.visits,
          ends: end.visits,
          score,
        };
    }
  }
  if (!best) return [];

  return best.starts.map((startVisit, index) => {
    const endVisit = best!.ends[index];
    const startRouteIndex = Math.round(
      (startVisit.startRouteIndex + startVisit.endRouteIndex) / 2,
    );
    const endRouteIndex = Math.round(
      (endVisit.startRouteIndex + endVisit.endRouteIndex) / 2,
    );
    const startT = Math.round((startVisit.startT + startVisit.endT) / 2);
    const endT = Math.round((endVisit.startT + endVisit.endT) / 2);
    const intervalSamples = samples.filter(
      (sample) => sample.t >= startT && sample.t <= endT,
    );
    const startDistance = intervalSamples.find((sample) =>
      finite(sample.distance_m),
    )?.distance_m;
    const endDistance = [...intervalSamples]
      .reverse()
      .find((sample) => finite(sample.distance_m))?.distance_m;
    return {
      startT,
      endT,
      durationS: endT - startT,
      distanceM:
        startDistance != null && endDistance != null
          ? Math.max(0, endDistance - startDistance)
          : null,
      avgGradePct: average(
        intervalSamples.map((sample) => sample.grade_pct).filter(finite),
      ),
      avgHeartRateBpm: average(
        intervalSamples.map((sample) => sample.hr).filter(finite),
      ),
      coordinates: route
        .slice(startRouteIndex, endRouteIndex + 1)
        .map((point) => [point.sample.longitude!, point.sample.latitude!]),
    };
  });
}
