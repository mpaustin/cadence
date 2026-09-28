import { useCallback, useEffect, useMemo, useState } from "react";
import type { Session } from "@supabase/supabase-js";
import { api } from "./api";

type MetricKey =
  "hr" | "power" | "speed_mps" | "cadence" | "altitude_m" | "temperature_c";
type Sample = { t: number } & Partial<Record<MetricKey, number>>;
type Workout = {
  id: string;
  started_at: string;
  name: string;
  activity_type: string;
  distance_m: number | null;
  moving_time_s: number | null;
  elapsed_time_s: number | null;
  elevation_gain_m: number | null;
  avg_heart_rate_bpm: number | null;
  max_heart_rate_bpm: number | null;
  avg_power_w: number | null;
  avg_cadence_rpm: number | null;
  avg_speed_mps: number | null;
  calories: number | null;
};
type Detail = { workout: Workout; samples: Sample[] };
type Metric = {
  key: MetricKey;
  label: string;
  unit: string;
  color: string;
  display: (value: number) => number;
  decimals: number;
};

const METRICS: Metric[] = [
  {
    key: "hr",
    label: "Heart rate",
    unit: "bpm",
    color: "#d75d58",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "power",
    label: "Power",
    unit: "W",
    color: "#9566c8",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "speed_mps",
    label: "Speed",
    unit: "mph",
    color: "#3987a8",
    display: (v) => v * 2.236936,
    decimals: 1,
  },
  {
    key: "cadence",
    label: "Cadence",
    unit: "rpm",
    color: "#bb7d36",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "altitude_m",
    label: "Elevation",
    unit: "ft",
    color: "#658750",
    display: (v) => v * 3.28084,
    decimals: 0,
  },
  {
    key: "temperature_c",
    label: "Temperature",
    unit: "°F",
    color: "#9b6864",
    display: (v) => (v * 9) / 5 + 32,
    decimals: 0,
  },
];

function duration(value: number | null) {
  if (value == null) return null;
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  return hours
    ? `${hours}h ${String(minutes).padStart(2, "0")}m`
    : `${minutes}m`;
}

function chartTime(seconds: number) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remaining = Math.floor(seconds % 60);
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}`
    : `${minutes}:${String(remaining).padStart(2, "0")}`;
}

function formatted(value: number, decimals: number) {
  return value.toLocaleString("en-US", {
    maximumFractionDigits: decimals,
    minimumFractionDigits: decimals,
  });
}

type ChartPoint = { t: number; value: number; x: number; y: number };
const WIDTH = 1000;
const HEIGHT = 320;
const LEFT = 58;
const RIGHT = 18;
const TOP = 20;
const BOTTOM = 42;

function MetricChart({
  samples,
  metric,
}: {
  samples: Sample[];
  metric: Metric;
}) {
  const [hovered, setHovered] = useState<ChartPoint | null>(null);
  const chart = useMemo(() => {
    const raw = samples
      .filter(
        (sample) =>
          sample[metric.key] != null && Number.isFinite(sample[metric.key]),
      )
      .map((sample) => ({
        t: sample.t,
        value: metric.display(sample[metric.key]!),
      }))
      .sort((a, b) => a.t - b.t);
    const lastTime = Math.max(1, samples.at(-1)?.t ?? 1, raw.at(-1)?.t ?? 1);
    let smallest = Number.POSITIVE_INFINITY;
    let largest = Number.NEGATIVE_INFINITY;
    for (const point of raw) {
      smallest = Math.min(smallest, point.value);
      largest = Math.max(largest, point.value);
    }
    const padding = Math.max(1, (largest - smallest) * 0.08);
    const low =
      metric.key === "temperature_c" || metric.key === "altitude_m"
        ? smallest - padding
        : Math.max(0, smallest - padding);
    const high = largest + padding;
    const plotWidth = WIDTH - LEFT - RIGHT;
    const plotHeight = HEIGHT - TOP - BOTTOM;
    const points = raw.map((point) => ({
      ...point,
      x: LEFT + (point.t / lastTime) * plotWidth,
      y: TOP + ((high - point.value) / (high - low)) * plotHeight,
    }));
    let previous: ChartPoint | null = null;
    const path = points
      .map((point) => {
        const command = previous && point.t - previous.t <= 30 ? "L" : "M";
        previous = point;
        return `${command}${point.x.toFixed(1)},${point.y.toFixed(1)}`;
      })
      .join(" ");
    return { points, path, low, high, lastTime, plotWidth, plotHeight };
  }, [samples, metric]);

  function trackPointer(event: React.PointerEvent<SVGSVGElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * WIDTH;
    const t = Math.max(
      0,
      Math.min(chart.lastTime, ((x - LEFT) / chart.plotWidth) * chart.lastTime),
    );
    const points = chart.points;
    let lo = 0;
    let hi = points.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (points[mid].t < t) lo = mid + 1;
      else hi = mid;
    }
    const next = points[Math.min(lo, points.length - 1)];
    const previous = points[Math.max(0, lo - 1)];
    setHovered(
      Math.abs(next.t - t) < Math.abs(previous.t - t) ? next : previous,
    );
  }

  return (
    <div className="chart-shell">
      <div className="chart-head">
        <strong>{metric.label}</strong>
        <span>
          {hovered
            ? `${formatted(hovered.value, metric.decimals)} ${metric.unit} · ${chartTime(hovered.t)}`
            : metric.unit}
        </span>
      </div>
      <svg
        className="metric-chart"
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={`${metric.label} across workout time`}
        onPointerMove={trackPointer}
        onPointerLeave={() => setHovered(null)}
      >
        {[0, 1, 2, 3, 4].map((index) => {
          const y = TOP + (index / 4) * chart.plotHeight;
          const value = chart.high - (index / 4) * (chart.high - chart.low);
          return (
            <g key={index}>
              <line
                x1={LEFT}
                x2={WIDTH - RIGHT}
                y1={y}
                y2={y}
                className="chart-grid"
              />
              <text
                x={LEFT - 10}
                y={y + 4}
                textAnchor="end"
                className="chart-tick"
              >
                {formatted(value, metric.decimals)}
              </text>
            </g>
          );
        })}
        {[0, 1, 2, 3, 4].map((index) => {
          const x = LEFT + (index / 4) * chart.plotWidth;
          return (
            <text
              key={index}
              x={x}
              y={HEIGHT - 12}
              textAnchor={
                index === 0 ? "start" : index === 4 ? "end" : "middle"
              }
              className="chart-tick"
            >
              {chartTime((index / 4) * chart.lastTime)}
            </text>
          );
        })}
        <path
          d={chart.path}
          fill="none"
          stroke={metric.color}
          strokeWidth="2.5"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {chart.points.length === 1 && (
          <circle
            cx={chart.points[0].x}
            cy={chart.points[0].y}
            r="4"
            fill={metric.color}
          />
        )}
        {hovered && (
          <g>
            <line
              x1={hovered.x}
              x2={hovered.x}
              y1={TOP}
              y2={HEIGHT - BOTTOM}
              className="chart-crosshair"
            />
            <circle
              cx={hovered.x}
              cy={hovered.y}
              r="5"
              fill="#fff"
              stroke={metric.color}
              strokeWidth="2.5"
            />
          </g>
        )}
      </svg>
    </div>
  );
}

export default function WorkoutDetail({
  session,
  workoutId,
  onBack,
  onSignOut,
}: {
  session: Session;
  workoutId: string;
  onBack: () => void;
  onSignOut: () => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedKey, setSelectedKey] = useState<MetricKey>("hr");
  const load = useCallback(async () => {
    setLoading(true);
    try {
      setDetail(
        await api<Detail>(`/api/workouts/${workoutId}`, session.access_token),
      );
      setError("");
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not load workout.",
      );
    } finally {
      setLoading(false);
    }
  }, [workoutId, session.access_token]);
  useEffect(() => {
    void load();
  }, [load]);

  const workout = detail?.workout;
  const samples = detail?.samples ?? [];
  const availableMetrics = METRICS.filter((metric) =>
    samples.some(
      (sample) =>
        sample[metric.key] != null && Number.isFinite(sample[metric.key]),
    ),
  );
  const activeMetric =
    availableMetrics.find((metric) => metric.key === selectedKey) ??
    availableMetrics[0];
  const stats = workout
    ? [
        workout.distance_m != null && {
          label: "Distance",
          value: `${formatted(workout.distance_m / 1609.344, 1)} mi`,
        },
        workout.moving_time_s != null && {
          label: "Moving time",
          value: duration(workout.moving_time_s)!,
        },
        workout.elevation_gain_m != null && {
          label: "Elevation gain",
          value: `${Math.round(workout.elevation_gain_m * 3.28084).toLocaleString()} ft`,
        },
        workout.avg_speed_mps != null && {
          label: "Avg speed",
          value: `${formatted(workout.avg_speed_mps * 2.236936, 1)} mph`,
        },
        workout.avg_heart_rate_bpm != null && {
          label: "Avg heart rate",
          value: `${workout.avg_heart_rate_bpm} bpm`,
        },
        workout.max_heart_rate_bpm != null && {
          label: "Max heart rate",
          value: `${workout.max_heart_rate_bpm} bpm`,
        },
        workout.avg_power_w != null && {
          label: "Avg power",
          value: `${workout.avg_power_w} W`,
        },
        workout.avg_cadence_rpm != null && {
          label: "Avg cadence",
          value: `${formatted(workout.avg_cadence_rpm, 0)} rpm`,
        },
        workout.calories != null && {
          label: "Calories",
          value: workout.calories.toLocaleString(),
        },
      ].filter((item): item is { label: string; value: string } =>
        Boolean(item),
      )
    : [];

  return (
    <div className="app-shell">
      <header className="topbar">
        <a
          className="brand"
          href="/"
          onClick={(event) => {
            if (
              event.button !== 0 ||
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            )
              return;
            event.preventDefault();
            onBack();
          }}
        >
          <span className="brand-mark">C</span>
          <span>CADENCE</span>
        </a>
        <div className="top-actions">
          <span className="user-email">{session.user.email}</span>
          <button className="text-button" onClick={onSignOut}>
            Sign out <span aria-hidden>↗</span>
          </button>
        </div>
      </header>
      <main className="dashboard detail-main">
        <a
          className="back-link"
          href="/"
          onClick={(event) => {
            if (
              event.button !== 0 ||
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            )
              return;
            event.preventDefault();
            onBack();
          }}
        >
          ← Workouts
        </a>
        {loading && <p className="detail-state">Loading workout…</p>}
        {error && (
          <p className="error-box" role="alert">
            {error} <button onClick={() => void load()}>Retry</button>
          </p>
        )}
        {workout && !loading && (
          <>
            <div className="detail-heading">
              <div>
                <h1>{workout.name}</h1>
                <p>
                  {new Date(workout.started_at).toLocaleString("en-US", {
                    weekday: "long",
                    month: "long",
                    day: "numeric",
                    year: "numeric",
                    hour: "numeric",
                    minute: "2-digit",
                  })}
                </p>
              </div>
              <span className="type-tag">{workout.activity_type}</span>
            </div>
            <section className="stat-grid" aria-label="Workout statistics">
              {stats.map((stat) => (
                <div className="stat-card" key={stat.label}>
                  <span>{stat.label}</span>
                  <strong>{stat.value}</strong>
                </div>
              ))}
            </section>
            <section className="metric-section" aria-label="Workout metrics">
              {activeMetric ? (
                <>
                  <div
                    className="metric-tabs"
                    role="tablist"
                    aria-label="Chart metric"
                  >
                    {availableMetrics.map((metric) => (
                      <button
                        key={metric.key}
                        type="button"
                        role="tab"
                        aria-selected={metric.key === activeMetric.key}
                        className={
                          metric.key === activeMetric.key ? "active" : ""
                        }
                        onClick={() => setSelectedKey(metric.key)}
                      >
                        {metric.label}
                      </button>
                    ))}
                  </div>
                  <MetricChart
                    key={activeMetric.key}
                    samples={samples}
                    metric={activeMetric}
                  />
                </>
              ) : (
                <p className="detail-state">
                  No recorded metrics for this workout.
                </p>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
