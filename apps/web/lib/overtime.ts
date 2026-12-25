import type { LoadFinding, LoadProfile, Timeline } from "./api/types";

export const PROFILE_KINDS = ["day", "week", "spike", "ramp", "launch", "steady"] as const;
export type SimpleKind = (typeof PROFILE_KINDS)[number];

export const PROFILE_WORDS: Record<SimpleKind | "points", { title: string; say: string }> = {
  day: { title: "A day", say: "Quiet at night, busy at its peak hour, every day the same." },
  week: { title: "A week", say: "Seven of those days." },
  spike: { title: "A spike", say: "Up fast, stays for a while, comes back." },
  ramp: { title: "A ramp", say: "Grows from one level to another and stays there." },
  launch: { title: "A launch", say: "Jumps up, then fades." },
  steady: { title: "Steady", say: "The same all the time." },
  points: { title: "Your own figures", say: "The points this scenario was saved with." },
};

export interface ProfileField {
  key: "peak" | "peak_hour" | "trough" | "to" | "at" | "rise" | "hold" | "half_life" | "duration";
  label: string;
  /** `times`: a multiple of the average. `minutes` and `hours` are stored as seconds. */
  unit: "times" | "hour" | "minutes" | "hours";
  value: number;
  min: number;
  max: number;
}

const f = (
  key: ProfileField["key"],
  label: string,
  unit: ProfileField["unit"],
  value: number,
  min: number,
  max: number,
): ProfileField => ({ key, label, unit, value, min, max });

/** The few numbers worth asking for, with the server's own defaults. */
export const PROFILE_FIELDS: Record<SimpleKind, ProfileField[]> = {
  day: [
    f("peak", "Peak, times the average", "times", 2, 1, 24),
    f("peak_hour", "Peak hour", "hour", 20, 0, 23),
    f("trough", "Quietest, times the average", "times", 0.3, 0, 1),
  ],
  week: [
    f("peak", "Peak, times the average", "times", 2, 1, 24),
    f("peak_hour", "Peak hour", "hour", 20, 0, 23),
  ],
  spike: [
    f("to", "Goes up to, times the average", "times", 5, 1, 1000),
    f("rise", "Gets there in, minutes", "minutes", 1, 0, 1440),
    f("hold", "Stays for, minutes", "minutes", 30, 0, 10080),
  ],
  ramp: [
    f("to", "Grows to, times the average", "times", 3, 0, 1000),
    f("rise", "Gets there in, minutes", "minutes", 60, 0, 10080),
  ],
  launch: [
    f("to", "Jumps to, times the average", "times", 8, 1, 1000),
    f("half_life", "Half gone after, hours", "hours", 2, 0.1, 168),
  ],
  steady: [f("duration", "For, hours", "hours", 24, 1, 744)],
};

const SECONDS = { times: 1, hour: 1, minutes: 60, hours: 3600 } as const;

/** "90s", "10m", "2h", "1d" or a plain number, as seconds. */
export function seconds(value: unknown): number | null {
  if (typeof value === "number") return value;
  if (typeof value !== "string") return null;
  const m = /^\s*([\d.]+)\s*(ms|s|m|h|d)?\s*$/.exec(value);
  if (!m) return null;
  const unit = { ms: 0.001, s: 1, m: 60, h: 3600, d: 86_400 }[m[2] ?? "s"] ?? 1;
  return Number(m[1]) * unit;
}

/** What a field shows for a profile. */
export function fieldValue(profile: LoadProfile, field: ProfileField): number {
  const set = seconds(profile[field.key]);
  return set === null ? field.value : set / SECONDS[field.unit];
}

export function withField(profile: LoadProfile, field: ProfileField, value: number): LoadProfile {
  return { ...profile, [field.key]: value * SECONDS[field.unit] };
}

export function newProfile(kind: SimpleKind): LoadProfile {
  return PROFILE_FIELDS[kind].reduce<LoadProfile>((p, x) => withField(p, x, x.value), { kind });
}

/** A moment of a profile: a clock time for days and weeks, else time since its start. */
export function moment(s: number, profile: Timeline["profile"]): string {
  const clock = profile.kind === "day" || profile.kind === "week";
  const two = (n: number) => String(Math.floor(n)).padStart(2, "0");
  if (clock) {
    const time = `${two((s % 86_400) / 3600)}:${two((s % 3600) / 60)}`;
    if (profile.duration_s <= 86_400) return time;
    const day = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][Math.floor(s / 86_400) % 7];
    return `${day ?? ""} ${time}`;
  }
  return s < 1 ? "the start" : `${spell(s)} in`;
}

/** "40 s", "12 min", "2 h 10 min", "3 days". */
export function spell(s: number): string {
  if (s < 90) return `${String(Math.round(s))} s`;
  const min = Math.round(s / 60);
  if (min < 90) return `${String(min)} min`;
  if (s >= 2 * 86_400) return `${String(Math.round((s / 86_400) * 10) / 10)} days`;
  const h = Math.floor(min / 60);
  return min % 60 ? `${String(h)} h ${String(min % 60)} min` : `${String(h)} h`;
}

/** "at 19:40, for 2 h 10 min" */
export function whenFound(x: LoadFinding, t: Timeline): string {
  const at = moment(x.at_s, t.profile);
  const start = at === "the start" ? "From the start" : at.endsWith(" in") ? at : `At ${at}`;
  return x.lasts_s > 0 ? `${start}, for ${spell(x.lasts_s)}` : start;
}

/** Everything people ask for at each point, all actions together. */
export function offered(t: Timeline): { asked: number[]; served: number[] } {
  const sum = (pick: (a: Timeline["actions"][number]) => number[]) =>
    t.times_s.map((_, i) => t.actions.reduce((n, a) => n + (pick(a)[i] ?? 0), 0));
  return { asked: sum((a) => a.offered_per_s), served: sum((a) => a.served_per_s) };
}

/** Findings in the order they happen, each with the number it has on the chart. */
export function numbered(t: Timeline): { n: number; index: number; finding: LoadFinding }[] {
  return t.findings
    .map((finding, index) => ({ index, finding }))
    .sort((a, b) => a.finding.at_s - b.finding.at_s || a.index - b.index)
    .map((x, i) => ({ ...x, n: i + 1 }));
}
