import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import type { Session } from "@supabase/supabase-js";
import { configured, supabase } from "./supabase";
import { api } from "./api";
import { formatElevationGain, formatMovingTime } from "./format";
import WorkoutDetail from "./WorkoutDetail";
import FtpModal, { type FtpRecord } from "./FtpModal";
import {
  averageEstimatedPower,
  calculatePowerLoad,
  estimateRoadPowerSamples,
  type RoadPowerSettings,
} from "./roadPowerEstimate";

type Workout = {
  id: string;
  started_at: string;
  name: string;
  activity_type: string;
  distance_m: number | null;
  moving_time_s: number | null;
  elevation_gain_m: number | null;
  avg_heart_rate_bpm: number | null;
  avg_power_w: number | null;
  power_load?: number | null;
  power_load_estimated?: boolean | null;
  avg_estimated_power_w?: number | null;
  power_calculation_version?: number | null;
};
type WorkoutResponse = {
  items: Workout[];
  total: number;
  page: number;
  page_size: number;
};
type WeeklyEffortSource = {
  items: Workout[];
  weeks: number;
  started_at: string;
};
type ConnectionResponse = {
  connected: boolean;
  account: { garmin_login: string; last_synced_at: string | null } | null;
};
type StravaConnectionResponse = {
  connected: boolean;
  account: {
    athlete_name: string | null;
    last_synced_at: string | null;
  } | null;
};
type PowerStream = {
  t: number;
  speed_mps?: number;
  grade_pct?: number;
  power?: number;
  estimated_power_w?: number;
};
type ListedPowerLoad = { value: number | null; estimated: boolean };
type SyncRequest = {
  id: string;
  status: "pending" | "running" | "completed" | "failed";
  error: string | null;
};

const miles = (value: number | null) =>
  value == null ? "—" : `${(value / 1609.344).toFixed(1)} mi`;
const weeklyDuration = (seconds: number) => {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.round((seconds % 3600) / 60);
  if (hours && minutes === 60) return `${hours + 1}h`;
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
};
const signupsEnabled = import.meta.env.VITE_SIGNUPS_ENABLED === "true";

function ComputedValueSpinner() {
  return (
    <span
      className="computed-value-loading"
      role="status"
      aria-label="Calculating"
    >
      <span className="loading-spinner" aria-hidden="true" />
    </span>
  );
}

function WorkoutTableSkeleton() {
  return Array.from({ length: 6 }, (_, row) => (
    <tr className="workout-skeleton-row" aria-hidden="true" key={row}>
      {Array.from({ length: 8 }, (_, column) => (
        <td key={column}>
          <span className="workout-skeleton-bar" />
        </td>
      ))}
    </tr>
  ));
}

function startOfWeek(value: Date) {
  const start = new Date(value);
  start.setHours(0, 0, 0, 0);
  start.setDate(start.getDate() - ((start.getDay() + 6) % 7));
  return start;
}

function WeeklyEffortChart({
  workouts,
  powerLoads,
  loading,
  onActiveWeekChange,
}: {
  workouts: Workout[];
  powerLoads: Record<string, ListedPowerLoad>;
  loading: boolean;
  onActiveWeekChange?: (weekStart: number | null) => void;
}) {
  const chartElement = useRef<SVGSVGElement>(null);
  const [width, setWidth] = useState(1000);
  const [hovered, setHovered] = useState<number | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  useEffect(() => {
    const element = chartElement.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      setWidth(
        Math.max(300, Math.min(1000, Math.round(entry.contentRect.width))),
      );
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const chart = useMemo(() => {
    const currentWeek = startOfWeek(new Date());
    const weeks = Array.from({ length: 12 }, (_, index) => {
      const start = new Date(currentWeek);
      start.setDate(start.getDate() - (11 - index) * 7);
      return {
        start,
        value: 0,
        rides: 0,
        distanceM: 0,
        elevationM: 0,
        movingTimeS: 0,
      };
    });
    const firstWeek = weeks[0].start.getTime();
    for (const workout of workouts) {
      const workoutWeek = startOfWeek(new Date(workout.started_at)).getTime();
      const index = Math.round((workoutWeek - firstWeek) / 604_800_000);
      if (index < 0 || index >= weeks.length) continue;
      const load = powerLoads[workout.id]?.value;
      if (load != null && Number.isFinite(load)) weeks[index].value += load;
      weeks[index].rides += 1;
      weeks[index].distanceM += workout.distance_m ?? 0;
      weeks[index].elevationM += workout.elevation_gain_m ?? 0;
      weeks[index].movingTimeS += workout.moving_time_s ?? 0;
    }
    const compact = width < 560;
    const height = compact ? 210 : 250;
    const left = compact ? 10 : 18;
    const right = compact ? 46 : 72;
    const top = 24;
    const bottom = compact ? 34 : 40;
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    const maxEffort = Math.max(...weeks.map((week) => week.value), 0);
    const yMax = Math.max(50, Math.ceil(maxEffort / 50) * 50);
    const points = weeks.map((week, index) => ({
      ...week,
      x: left + (index / (weeks.length - 1)) * plotWidth,
      y: top + (1 - week.value / yMax) * plotHeight,
    }));
    const line = points
      .map(
        (point, index) =>
          `${index ? "L" : "M"}${point.x.toFixed(1)},${point.y.toFixed(1)}`,
      )
      .join(" ");
    const area = `${line} L${points.at(-1)!.x.toFixed(1)},${(top + plotHeight).toFixed(1)} L${points[0].x.toFixed(1)},${(top + plotHeight).toFixed(1)} Z`;
    const monthLabels = points.filter(
      (point, index) =>
        index === 0 ||
        point.start.getMonth() !== points[index - 1].start.getMonth(),
    );
    return {
      weeks,
      points,
      line,
      area,
      monthLabels,
      compact,
      height,
      left,
      right,
      top,
      bottom,
      plotWidth,
      plotHeight,
      yMax,
    };
  }, [workouts, powerLoads, width]);

  const activeIndex = hovered ?? selected ?? chart.points.length - 1;
  const active = chart.points[activeIndex];
  const highlightedWeek = hovered ?? selected;
  const highlightedWeekStart =
    highlightedWeek == null
      ? null
      : (chart.points[highlightedWeek]?.start.getTime() ?? null);
  useEffect(() => {
    onActiveWeekChange?.(highlightedWeekStart);
  }, [highlightedWeekStart, onActiveWeekChange]);
  useEffect(() => () => onActiveWeekChange?.(null), [onActiveWeekChange]);

  const nearestIndex = (event: ReactPointerEvent | ReactMouseEvent) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width) return null;
    const x = ((event.clientX - rect.left) / rect.width) * width;
    const ratio = (x - chart.left) / chart.plotWidth;
    return Math.max(
      0,
      Math.min(
        chart.points.length - 1,
        Math.round(ratio * (chart.points.length - 1)),
      ),
    );
  };
  const activeEnd = new Date(active.start);
  activeEnd.setDate(activeEnd.getDate() + 6);
  const weekLabel = `${active.start.toLocaleDateString("en-US", { month: "short", day: "numeric" })} – ${activeEnd.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}`;

  if (loading) {
    return (
      <section
        className="weekly-effort weekly-effort-loading"
        aria-label="Loading weekly effort"
      >
        <div className="weekly-effort-head">
          <h2>Past 12 weeks</h2>
          <span>Power load</span>
        </div>
        <div className="weekly-effort-skeleton" aria-hidden="true" />
      </section>
    );
  }

  return (
    <section className="weekly-effort" aria-labelledby="weekly-effort-title">
      <div className="weekly-effort-summary">
        <h2 id="weekly-effort-title">{weekLabel}</h2>
        <div className="weekly-effort-stats">
          <div>
            <span>Power load</span>
            <strong>{active.value.toFixed(1)}%</strong>
          </div>
          <div>
            <span>Distance</span>
            <strong>{(active.distanceM / 1609.344).toFixed(1)} mi</strong>
          </div>
          <div>
            <span>Elev gain</span>
            <strong>
              {formatElevationGain(active.elevationM)}
            </strong>
          </div>
          <div>
            <span>Time</span>
            <strong>{weeklyDuration(active.movingTimeS)}</strong>
          </div>
        </div>
      </div>
      <div className="weekly-effort-chart-title">
        <span>Past 12 weeks</span>
        <small>
          {active.rides} ride{active.rides === 1 ? "" : "s"}
        </small>
      </div>
      <svg
        ref={chartElement}
        className="weekly-effort-chart"
        viewBox={`0 0 ${width} ${chart.height}`}
        role="img"
        aria-label="Weekly power load for the past 12 weeks"
        onPointerMove={(event) => {
          const index = nearestIndex(event);
          if (index != null) setHovered(index);
        }}
        onPointerDown={(event) => {
          const index = nearestIndex(event);
          if (index != null) setHovered(index);
        }}
        onClick={(event) => {
          const index = nearestIndex(event);
          if (index != null) setSelected(index);
        }}
        onPointerLeave={() => setHovered(null)}
      >
        <defs>
          <linearGradient id="weekly-effort-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.28" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0.02" />
          </linearGradient>
        </defs>
        {[0, 0.5, 1].map((ratio) => {
          const y = chart.top + ratio * chart.plotHeight;
          const value = chart.yMax * (1 - ratio);
          return (
            <g key={ratio}>
              <line
                x1={chart.left}
                x2={width - chart.right}
                y1={y}
                y2={y}
                className="weekly-effort-grid"
              />
              <text
                x={width - chart.right + 10}
                y={y + 4}
                className="weekly-effort-axis"
              >
                {Math.round(value)}%
              </text>
            </g>
          );
        })}
        <path d={chart.area} fill="url(#weekly-effort-fill)" />
        <path d={chart.line} className="weekly-effort-line" />
        <line
          x1={active.x}
          x2={active.x}
          y1={chart.top}
          y2={chart.top + chart.plotHeight}
          className="weekly-effort-active-line"
        />
        {chart.points.map((point, index) => {
          const pointEnd = new Date(point.start);
          pointEnd.setDate(pointEnd.getDate() + 6);
          const pointLabel = `${point.start.toLocaleDateString("en-US", { month: "long", day: "numeric" })} through ${pointEnd.toLocaleDateString("en-US", { month: "long", day: "numeric" })}: ${point.value.toFixed(1)}% power load, ${point.rides} ride${point.rides === 1 ? "" : "s"}`;
          const isActive = activeIndex === index;
          return (
            <g
              key={point.start.toISOString()}
              className="weekly-effort-node"
              role="button"
              tabIndex={0}
              aria-label={pointLabel}
              onFocus={() => setHovered(index)}
              onBlur={() => setHovered(null)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  setSelected(index);
                }
              }}
            >
              {index === chart.points.length - 1 && (
                <circle
                  cx={point.x}
                  cy={point.y}
                  r={chart.compact ? 11 : 15}
                  className="weekly-effort-current-halo"
                />
              )}
              <circle
                cx={point.x}
                cy={point.y}
                r={chart.compact ? 14 : 12}
                className="weekly-effort-hit-target"
              />
              <circle
                cx={point.x}
                cy={point.y}
                r={isActive ? 6 : index === chart.points.length - 1 ? 5 : 4}
                className={
                  index === chart.points.length - 1
                    ? "weekly-effort-point is-current"
                    : "weekly-effort-point"
                }
              />
            </g>
          );
        })}
        {chart.monthLabels.map((point) => (
          <text
            key={point.start.toISOString()}
            x={point.x}
            y={chart.height - 8}
            textAnchor="start"
            className="weekly-effort-month"
          >
            {point.start
              .toLocaleDateString("en-US", { month: "short" })
              .toUpperCase()}
          </text>
        ))}
      </svg>
    </section>
  );
}

function AuthScreen() {
  const [signup, setSignup] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!supabase) return;
    setBusy(true);
    setMessage("");
    try {
      if (signup && signupsEnabled) {
        const { data, error } = await supabase.auth.signUp({
          email,
          password,
          options: { emailRedirectTo: window.location.origin },
        });
        if (error) throw error;
        if (!data.session)
          setMessage("Check your email for a confirmation link, then sign in.");
      } else {
        const { error } = await supabase.auth.signInWithPassword({
          email,
          password,
        });
        if (error) throw error;
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-shell">
      <section className="auth-panel">
        <div className="auth-card">
          <div className="brand">
            <span className="brand-mark">C</span>
            <span>CADENCE</span>
          </div>
          <h1>{signup ? "Create account" : "Sign in"}</h1>
          <form onSubmit={submit}>
            <label htmlFor="email">Email address</label>
            <input
              id="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="you@example.com"
            />
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              autoComplete={signup ? "new-password" : "current-password"}
              minLength={6}
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="••••••••"
            />
            {message && (
              <p className="form-message" role="status">
                {message}
              </p>
            )}
            <button className="primary-button" disabled={busy}>
              {busy ? "Please wait…" : signup ? "Create account" : "Sign in"}
              <span aria-hidden>→</span>
            </button>
          </form>
          {signupsEnabled && (
            <p className="auth-switch">
              {signup ? "Already have an account?" : "New here?"}{" "}
              <button
                onClick={() => {
                  setSignup(!signup);
                  setMessage("");
                }}
              >
                {signup ? "Sign in" : "Create an account"}
              </button>
            </p>
          )}
        </div>
      </section>
    </main>
  );
}

const SYNC_POLL_INTERVAL_MS = 10_000;
const SYNC_MAX_POLLS = 12 * 60_000 / SYNC_POLL_INTERVAL_MS;

function Dashboard({
  session,
  onSignOut,
  onOpenWorkout,
}: {
  session: Session;
  onSignOut: () => void;
  onOpenWorkout: (id: string) => void;
}) {
  const [page, setPage] = useState(1);
  const [workouts, setWorkouts] = useState<WorkoutResponse | null>(null);
  const [effortWorkouts, setEffortWorkouts] = useState<Workout[] | null>(null);
  const [loadingWorkouts, setLoadingWorkouts] = useState(true);
  const [highlightedWeekStart, setHighlightedWeekStart] = useState<number | null>(
    null,
  );
  const [connection, setConnection] = useState<ConnectionResponse | null>(null);
  const [stravaConnection, setStravaConnection] =
    useState<StravaConnectionResponse | null>(null);
  const [connectingStrava, setConnectingStrava] = useState(false);
  const [userId, setUserId] = useState("");
  const [error, setError] = useState("");
  const [effortError, setEffortError] = useState("");
  const [ftpRecords, setFtpRecords] = useState<FtpRecord[]>([]);
  const [ftpError, setFtpError] = useState("");
  const [ftpModalOpen, setFtpModalOpen] = useState(false);
  const [estimatedPower, setEstimatedPower] = useState<
    Record<string, number | null>
  >({});
  const [powerLoads, setPowerLoads] = useState<Record<string, ListedPowerLoad>>(
    {},
  );
  const [estimatingPower, setEstimatingPower] = useState(true);
  const [powerError, setPowerError] = useState(false);
  const [syncRequest, setSyncRequest] = useState<SyncRequest | null>(null);
  const [startingRefresh, setStartingRefresh] = useState(false);
  const [syncError, setSyncError] = useState("");
  const syncPollGeneration = useRef(0);

  const loadFtp = useCallback(async () => {
    try {
      const history = await api<{ items: FtpRecord[] }>(
        "/api/ftp",
        session.access_token,
      );
      setFtpRecords(history.items);
      setFtpError("");
    } catch (cause) {
      setFtpError(
        cause instanceof Error ? cause.message : "Could not load FTP history.",
      );
    }
  }, [session.access_token]);

  useEffect(() => {
    void loadFtp();
  }, [loadFtp]);

  const load = useCallback(async () => {
    setLoadingWorkouts(true);
    try {
      const [list, linked, stravaLinked, me] = await Promise.all([
        api<WorkoutResponse>(
          `/api/workouts?page=${page}`,
          session.access_token,
        ),
        api<ConnectionResponse>("/api/garmin-connection", session.access_token),
        api<StravaConnectionResponse>(
          "/api/strava-connection",
          session.access_token,
        ),
        api<{ user_id: string }>("/api/me", session.access_token),
      ]);
      setWorkouts(list);
      setConnection(linked);
      setStravaConnection(stravaLinked);
      setUserId(me.user_id);
      setError("");
    } catch (cause) {
      setWorkouts(null);
      setError(
        cause instanceof Error ? cause.message : "Could not load workouts.",
      );
    } finally {
      setLoadingWorkouts(false);
    }
  }, [page, session.access_token]);

  useEffect(() => {
    void load();
  }, [load]);

  const loadEffortWorkouts = useCallback(async () => {
    try {
      const source = await api<WeeklyEffortSource>(
        "/api/weekly-effort-source?weeks=12",
        session.access_token,
      );
      setEffortWorkouts(source.items);
      setEffortError("");
    } catch (cause) {
      setEffortWorkouts([]);
      setEffortError(
        cause instanceof Error
          ? cause.message
          : "Could not load weekly effort.",
      );
    }
  }, [session.access_token]);

  useEffect(() => {
    void loadEffortWorkouts();
  }, [loadEffortWorkouts]);

  useEffect(() => {
    if (window.location.pathname !== "/strava/callback") return;
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    const state = params.get("state");
    const expectedState = window.sessionStorage.getItem("strava-oauth-state");
    window.history.replaceState({}, "", "/");
    if (!code || !state || state !== expectedState) {
      setSyncError(
        "Strava authorization could not be verified. Please try again.",
      );
      return;
    }
    window.sessionStorage.removeItem("strava-oauth-state");
    let cancelled = false;
    setConnectingStrava(true);
    void api<StravaConnectionResponse>(
      "/api/strava/connect",
      session.access_token,
      { method: "POST", body: { code } },
    )
      .then(async (result) => {
        if (cancelled) return;
        setStravaConnection(result);
        await Promise.all([load(), loadEffortWorkouts()]);
      })
      .catch((cause) => {
        if (!cancelled)
          setSyncError(
            cause instanceof Error
              ? cause.message
              : "Could not connect Strava.",
          );
      })
      .finally(() => {
        if (!cancelled) setConnectingStrava(false);
      });
    return () => {
      cancelled = true;
    };
  }, [load, loadEffortWorkouts, session.access_token]);

  useEffect(
    () => () => {
      syncPollGeneration.current += 1;
    },
    [],
  );

  const refreshBusy =
    startingRefresh ||
    syncRequest?.status === "pending" ||
    syncRequest?.status === "running";
  const refreshLabel = startingRefresh
    ? "Refreshing"
    : syncRequest?.status === "pending"
      ? "Queued"
      : syncRequest?.status === "running"
        ? "Syncing"
        : syncRequest?.status === "completed"
          ? "Refreshed"
          : "Refresh";

  async function connectStrava() {
    setSyncError("");
    setConnectingStrava(true);
    try {
      const bytes = crypto.getRandomValues(new Uint8Array(24));
      const state = Array.from(bytes, (byte) =>
        byte.toString(16).padStart(2, "0"),
      ).join("");
      window.sessionStorage.setItem("strava-oauth-state", state);
      const redirectUri = `${window.location.origin}/strava/callback`;
      const result = await api<{ url: string }>(
        `/api/strava/authorize-url?redirect_uri=${encodeURIComponent(redirectUri)}&state=${encodeURIComponent(state)}`,
        session.access_token,
      );
      window.location.assign(result.url);
    } catch (cause) {
      setConnectingStrava(false);
      setSyncError(
        cause instanceof Error ? cause.message : "Could not connect Strava.",
      );
    }
  }

  async function refreshFromGarmin() {
    const generation = ++syncPollGeneration.current;
    setStartingRefresh(true);
    setSyncError("");
    try {
      if (stravaConnection?.connected) {
        await api<{ workouts_processed: number }>(
          "/api/strava/sync",
          session.access_token,
          { method: "POST", body: {} },
        );
      }
      let request = await api<SyncRequest>(
        "/api/sync-requests",
        session.access_token,
        { method: "POST", body: {} },
      );
      if (syncPollGeneration.current !== generation) return;
      setSyncRequest(request);
      setStartingRefresh(false);
      for (let attempt = 0; ; attempt += 1) {
        if (request.status === "completed") {
          await Promise.all([load(), loadEffortWorkouts()]);
          window.setTimeout(() => {
            if (syncPollGeneration.current === generation) setSyncRequest(null);
          }, 2500);
          return;
        }
        if (request.status === "failed") {
          throw new Error(request.error || "Garmin refresh failed.");
        }
        if (attempt >= SYNC_MAX_POLLS) {
          throw new Error("The refresh is still waiting for the Garmin worker.");
        }
        await new Promise((resolve) => window.setTimeout(resolve, SYNC_POLL_INTERVAL_MS));
        if (syncPollGeneration.current !== generation) return;
        request = await api<SyncRequest>(
          `/api/sync-requests/${request.id}`,
          session.access_token,
        );
        setSyncRequest(request);
      }
    } catch (cause) {
      if (syncPollGeneration.current !== generation) return;
      setSyncRequest(null);
      setSyncError(
        cause instanceof Error ? cause.message : "Could not refresh Garmin.",
      );
    } finally {
      if (syncPollGeneration.current === generation) setStartingRefresh(false);
    }
  }

  useEffect(() => {
    const listedWorkouts = workouts;
    if (!listedWorkouts || effortWorkouts == null) {
      setEstimatedPower({});
      setPowerLoads({});
      setEstimatingPower(false);
      setPowerError(false);
      return;
    }
    let cancelled = false;
    setEstimatedPower({});
    setPowerLoads({});
    setEstimatingPower(true);
    setPowerError(false);
    const allWorkouts = Array.from(
      new Map(
        [...effortWorkouts, ...listedWorkouts.items].map((workout) => [
          workout.id,
          workout,
        ]),
      ).values(),
    );
    const storedLoads: Record<string, ListedPowerLoad> = {};
    const storedAverages: Record<string, number | null> = {};
    for (const workout of allWorkouts) {
      if (workout.power_calculation_version == null) continue;
      storedLoads[workout.id] = {
        value: workout.power_load ?? null,
        estimated: workout.power_load_estimated ?? false,
      };
      storedAverages[workout.id] = workout.avg_estimated_power_w ?? null;
    }
    setPowerLoads(storedLoads);
    setEstimatedPower(storedAverages);
    // Calculated null is final. Fetch streams only for legacy/uncomputed rows.
    const candidates = allWorkouts.filter(
      (workout) => workout.power_calculation_version == null,
    );
    setEstimatingPower(candidates.length > 0);

    async function estimateListedWorkouts() {
      try {
        let next = 0;
        async function worker() {
          while (!cancelled && next < candidates.length) {
            const workout = candidates[next++];
            try {
              const detail = await api<{
                samples: PowerStream[];
                power_settings: RoadPowerSettings | null;
                ftp: { ftp_watts: number } | null;
              }>(`/api/workouts/${workout.id}`, session.access_token);
              const hasMeasuredPower = detail.samples.some(
                (sample) =>
                  sample.power != null && Number.isFinite(sample.power),
              );
              const powerSamples =
                !hasMeasuredPower && detail.power_settings
                  ? estimateRoadPowerSamples(
                      detail.samples,
                      detail.power_settings,
                    )
                  : detail.samples;
              const average =
                workout.avg_power_w == null && detail.power_settings
                  ? averageEstimatedPower(powerSamples)
                  : null;
              const load = detail.ftp
                ? calculatePowerLoad(powerSamples, detail.ftp.ftp_watts)
                : null;
              if (!cancelled) {
                setEstimatedPower((current) => ({
                  ...current,
                  [workout.id]: average,
                }));
                setPowerLoads((current) => ({
                  ...current,
                  [workout.id]: {
                    value: load,
                    estimated:
                      !hasMeasuredPower &&
                      powerSamples.some(
                        (sample) =>
                          sample.estimated_power_w != null &&
                          Number.isFinite(sample.estimated_power_w),
                      ),
                  },
                }));
              }
            } catch {
              if (!cancelled) {
                setPowerError(true);
                setEstimatedPower((current) => ({
                  ...current,
                  [workout.id]: null,
                }));
                setPowerLoads((current) => ({
                  ...current,
                  [workout.id]: { value: null, estimated: false },
                }));
              }
            }
          }
        }
        await Promise.all(
          Array.from({ length: Math.min(4, candidates.length) }, () =>
            worker(),
          ),
        );
      } catch {
        if (!cancelled) setPowerError(true);
      } finally {
        if (!cancelled) setEstimatingPower(false);
      }
    }
    void estimateListedWorkouts();
    return () => {
      cancelled = true;
    };
  }, [workouts, effortWorkouts, session.access_token]);
  const total = workouts?.total ?? 0;
  const currentFtp = ftpRecords.find(
    (record) =>
      new Date(`${record.effective_date}T00:00:00`).getTime() <= Date.now(),
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">C</span>
          <span>CADENCE</span>
        </div>
        <div className="top-actions">
          <span className="user-email">{session.user.email}</span>
          <button className="text-button" onClick={onSignOut}>
            Sign out <span aria-hidden>↗</span>
          </button>
        </div>
      </header>
      <main className="dashboard">
        <div className="page-heading">
          <h1>
            Workouts{" "}
            {workouts && (
              <span className="workout-count">({total.toLocaleString()})</span>
            )}
          </h1>
          <div className="page-heading-actions">
            {stravaConnection?.connected === false && (
              <button
                className="strava-trigger"
                type="button"
                disabled={connectingStrava}
                onClick={() => void connectStrava()}
              >
                {connectingStrava && (
                  <span className="loading-spinner" aria-hidden="true" />
                )}
                <strong>
                  {connectingStrava ? "Connecting" : "Connect Strava"}
                </strong>
              </button>
            )}
            <button
              className="sync-trigger"
              type="button"
              disabled={
                refreshBusy || connection?.connected === false || connectingStrava
              }
              onClick={() => void refreshFromGarmin()}
            >
              {refreshBusy ? (
                <span className="loading-spinner" aria-hidden="true" />
              ) : (
                <span className="sync-icon" aria-hidden="true">
                  ↻
                </span>
              )}
              <strong>{refreshLabel}</strong>
            </button>
            <button
              className="ftp-trigger"
              type="button"
              onClick={() => setFtpModalOpen(true)}
            >
              <span>FTP</span>
              <strong>
                {currentFtp ? `${currentFtp.ftp_watts} W` : "Add FTP"}
              </strong>
            </button>
          </div>
        </div>
        {syncError && (
          <p className="error-box" role="alert">
            {syncError}{" "}
            <button onClick={() => void refreshFromGarmin()}>Retry</button>
          </p>
        )}
        {ftpError && (
          <p className="error-box" role="alert">
            {ftpError} <button onClick={() => void loadFtp()}>Retry</button>
          </p>
        )}
        {connection?.connected === false && (
          <section className="connection-banner">
            <div className="connection-icon">↗</div>
            <div>
              <strong>Garmin connection pending</strong>
              <p>Run the GarminDB worker after configuring your account.</p>
              {userId && (
                <button
                  className="copy-id"
                  onClick={() => void navigator.clipboard.writeText(userId)}
                >
                  Copy account ID for Garmin setup
                </button>
              )}
            </div>
            <span className="status-pill">Setup needed</span>
          </section>
        )}
        <section className="workout-section">
          {error && (
            <p className="error-box" role="alert">
              {error} <button onClick={() => void load()}>Retry</button>
            </p>
          )}
          {powerError && (
            <p className="error-box" role="alert">
              Could not calculate estimated power for some workouts.{" "}
              <button onClick={() => void load()}>Retry</button>
            </p>
          )}
          {effortError && (
            <p className="error-box" role="alert">
              {effortError}{" "}
              <button onClick={() => void loadEffortWorkouts()}>Retry</button>
            </p>
          )}
          <WeeklyEffortChart
            workouts={effortWorkouts ?? []}
            powerLoads={powerLoads}
            loading={
              loadingWorkouts || effortWorkouts == null || estimatingPower
            }
            onActiveWeekChange={setHighlightedWeekStart}
          />
          <div className="table-wrap">
            <table className="workout-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Workout</th>
                  <th>Power load</th>
                  <th>Distance</th>
                  <th>Moving</th>
                  <th>Elevation</th>
                  <th>Avg HR</th>
                  <th>Avg power</th>
                </tr>
              </thead>
              <tbody aria-busy={loadingWorkouts}>
                {loadingWorkouts && <WorkoutTableSkeleton />}
                {!loadingWorkouts &&
                  workouts?.items.map((workout) => (
                    <tr
                      key={workout.id}
                      className={
                        highlightedWeekStart != null &&
                        startOfWeek(new Date(workout.started_at)).getTime() ===
                          highlightedWeekStart
                          ? "workout-row is-in-selected-week"
                          : "workout-row"
                      }
                      onClick={(event) => {
                        if (
                          event.defaultPrevented ||
                          event.button !== 0 ||
                          event.metaKey ||
                          event.ctrlKey ||
                          event.shiftKey ||
                          event.altKey
                        )
                          return;
                        onOpenWorkout(workout.id);
                      }}
                    >
                      <td className="date-cell">
                        {new Intl.DateTimeFormat("en-US", {
                          month: "short",
                          day: "numeric",
                          year: "numeric",
                        }).format(new Date(workout.started_at))}
                      </td>
                      <td className="name-cell">
                        <a
                          className="workout-link"
                          href={`/workouts/${workout.id}`}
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
                            onOpenWorkout(workout.id);
                          }}
                        >
                          {workout.name}
                        </a>
                      </td>
                      <td>
                        {powerLoads[workout.id]?.value != null ? (
                          <span className="estimated-value">
                            {powerLoads[workout.id].value!.toFixed(1)}%
                            {powerLoads[workout.id].estimated && (
                              <span
                                className="estimate-marker"
                                title="Estimated"
                                aria-label="Estimated"
                              >
                                *
                              </span>
                            )}
                          </span>
                        ) : !(workout.id in powerLoads) && estimatingPower ? (
                          <ComputedValueSpinner />
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>{miles(workout.distance_m)}</td>
                      <td>{formatMovingTime(workout.moving_time_s)}</td>
                      <td>{formatElevationGain(workout.elevation_gain_m)}</td>
                      <td>
                        {workout.avg_heart_rate_bpm == null
                          ? "—"
                          : `${workout.avg_heart_rate_bpm} bpm`}
                      </td>
                      <td>
                        {workout.avg_power_w != null ? (
                          `${workout.avg_power_w} W`
                        ) : estimatedPower[workout.id] != null ? (
                          <span className="estimated-value">
                            {estimatedPower[workout.id]} W
                            <span
                              className="estimate-marker"
                              title="Estimated"
                              aria-label="Estimated"
                            >
                              *
                            </span>
                          </span>
                        ) : !(workout.id in estimatedPower) &&
                          estimatingPower ? (
                          <ComputedValueSpinner />
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  ))}
                {!loadingWorkouts && workouts?.items.length === 0 && (
                  <tr>
                    <td colSpan={8} className="empty-state">
                      <span className="empty-icon">↝</span>
                      <strong>No workouts yet</strong>
                      <p>
                        Once Garmin or Strava syncs, your activities will appear
                        here automatically.
                      </p>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {total > (workouts?.page_size ?? 20) && (
            <nav className="pagination" aria-label="Workout pages">
              <span>
                Page {page} of {Math.ceil(total / (workouts?.page_size ?? 20))}
              </span>
              <div>
                <button
                  disabled={loadingWorkouts || page <= 1}
                  onClick={() => setPage(page - 1)}
                >
                  ← Previous
                </button>
                <button
                  disabled={
                    loadingWorkouts ||
                    page * (workouts?.page_size ?? 20) >= total
                  }
                  onClick={() => setPage(page + 1)}
                >
                  Next →
                </button>
              </div>
            </nav>
          )}
        </section>
      </main>
      {ftpModalOpen && (
        <FtpModal
          session={session}
          records={ftpRecords}
          onClose={() => setFtpModalOpen(false)}
          onSaved={async () => {
            await Promise.all([loadFtp(), load(), loadEffortWorkouts()]);
          }}
        />
      )}
    </div>
  );
}

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [startupError, setStartupError] = useState("");
  const [pathname, setPathname] = useState(window.location.pathname);
  useEffect(() => {
    if (!loading) window.dispatchEvent(new Event("cadence:ready"));
  }, [loading]);
  useEffect(() => {
    const updatePath = () => setPathname(window.location.pathname);
    window.addEventListener("popstate", updatePath);
    return () => window.removeEventListener("popstate", updatePath);
  }, []);
  function navigate(path: string) {
    window.history.pushState({}, "", path);
    setPathname(path);
    window.scrollTo(0, 0);
  }
  useEffect(() => {
    const client = supabase;
    if (!client) {
      setLoading(false);
      return;
    }
    let active = true;
    let restoring = false;
    let generation = 0;
    let timeout: number | undefined;

    const finishRestore = () => {
      window.clearTimeout(timeout);
      restoring = false;
      generation++;
    };

    const restoreSession = () => {
      if (!active || restoring) return;
      restoring = true;
      const request = ++generation;
      timeout = window.setTimeout(() => {
        if (!active || request !== generation) return;
        finishRestore();
        setStartupError("Cadence took too long to open.");
        setLoading(false);
        window.dispatchEvent(new Event("cadence:session-stalled"));
      }, 2_000);

      void client.auth
        .getSession()
        .then(({ data, error }) => {
          if (error) throw error;
          if (!active || request !== generation) return;
          finishRestore();
          setSession(data.session);
          setStartupError("");
          setLoading(false);
        })
        .catch(() => {
          if (!active || request !== generation) return;
          finishRestore();
          setStartupError("Cadence could not restore your session.");
          setLoading(false);
          window.dispatchEvent(new Event("cadence:session-stalled"));
        });
    };

    restoreSession();
    const { data: listener } = client.auth.onAuthStateChange(
      (_event, nextSession) => {
        if (!active) return;
        finishRestore();
        setSession(nextSession);
        setStartupError("");
        setLoading(false);
      },
    );
    const resume = () => restoreSession();
    const resumeVisiblePage = () => {
      if (document.visibilityState === "visible") restoreSession();
    };
    window.addEventListener("pageshow", resume);
    document.addEventListener("visibilitychange", resumeVisiblePage);
    return () => {
      active = false;
      finishRestore();
      listener.subscription.unsubscribe();
      window.removeEventListener("pageshow", resume);
      document.removeEventListener("visibilitychange", resumeVisiblePage);
    };
  }, []);
  if (!configured)
    return (
      <main className="setup-screen">
        <div className="brand">
          <span className="brand-mark">C</span>
          <span>CADENCE</span>
        </div>
        <h1>Ready for your Supabase project</h1>
        <p>
          Copy <code>.env.example</code> to <code>.env.local</code> and add the
          publishable key.
        </p>
      </main>
    );
  if (loading) return <div className="loading">Loading Cadence…</div>;
  if (startupError)
    return (
      <main className="startup-error">
        <div className="brand">
          <span className="brand-mark">C</span>
          <span>CADENCE</span>
        </div>
        <h1>Cadence couldn’t open</h1>
        <p>{startupError}</p>
        <button
          className="primary-button"
          onClick={() => window.location.reload()}
        >
          Try again <span aria-hidden>↻</span>
        </button>
      </main>
    );
  if (!session) return <AuthScreen />;
  const signOut = () => {
    setSession(null);
    void supabase?.auth.signOut({ scope: "local" });
  };
  const detailPath = pathname.match(/^\/workouts\/([0-9a-f-]{36})\/?$/i);
  return detailPath ? (
    <WorkoutDetail
      key={detailPath[1]}
      session={session}
      workoutId={detailPath[1]}
      onBack={() => navigate("/")}
      onSignOut={signOut}
    />
  ) : (
    <Dashboard
      session={session}
      onSignOut={signOut}
      onOpenWorkout={(id) => navigate(`/workouts/${id}`)}
    />
  );
}
