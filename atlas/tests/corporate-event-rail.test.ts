import { expect, it } from "vitest";
import {
  corporateEventLabel,
  eventGroups,
  locateCorporateEvents,
  type ChartAction,
} from "../src/chart/CorporateEventRail";
import { getMarketProfile } from "../src/market-data/MarketProfile";
const cash = (time: number): ChartAction => ({
  time,
  type: "dividend",
  value: 2.25,
  currency: "TWD",
});
const t = (s: string) => Date.parse(s) / 1000;
it("shrinks by available screen space, groups colliding targets, never invents or discards visible events", () => {
  const events = Array.from({ length: 14 }, (_, i) =>
    cash(1700000000 + i * 86400),
  );
  for (const spacing of [2, 7, 18, 45, 100]) {
    const rows = events.map((event, i) => ({ x: i * spacing, event }));
    const groups = eventGroups(rows, 390);
    expect(groups.flatMap((g) => g.entries)).toEqual(
      rows.filter((r) => r.x <= 390).map((r) => r.event),
    );
    for (let i = 1; i < groups.length; i++)
      expect(groups[i - 1]!.x + groups[i - 1]!.width / 2).toBeLessThan(
        groups[i]!.x - groups[i]!.width / 2,
      );
    if (spacing === 2) expect(groups[0]!.mode).toBe("dot");
    if (spacing === 45) expect(groups[2]!.mode).toBe("short");
    if (spacing === 100) expect(groups[1]!.mode).toBe("full");
  }
});
it("preserves mixed actions, originals and distinct local dates on one Taiwan weekly/monthly candle", () => {
  const bars = [
    { time: t("2025-05-04T16:00Z") },
    { time: t("2025-05-11T16:00Z") },
  ];
  const events = [
    cash(t("2025-05-05T01:00Z")),
    cash(t("2025-05-06T01:00Z")),
    { ...cash(t("2025-05-06T01:00Z")), type: "split" as const },
  ];
  for (const tf of ["1W", "1M"] as const) {
    const mapped = locateCorporateEvents(
      events,
      bars,
      tf,
      getMarketProfile("2330.TW"),
    );
    expect(mapped.map((e) => e.time)).toEqual(events.map(() => bars[0]!.time));
    expect(mapped.map((e) => e.date)).toEqual([
      "2025-05-05",
      "2025-05-06",
      "2025-05-06",
    ]);
    expect(
      eventGroups(
        mapped.map((e) => ({ x: 60, event: e.event })),
        200,
      )[0]!.entries,
    ).toEqual(events);
  }
  expect(
    locateCorporateEvents(
      events.slice(1),
      bars,
      "1D",
      getMarketProfile("2330.TW"),
    ),
  ).toEqual([]);
});


it("left-aligns the last dividend’s amount inside a 600px rail without changing its event", () => {
  const last = { ...cash(t("2026-12-10T01:00Z")), value: 7 };
  const groups = eventGroups([{ x: 496, event: cash(1) }, { x: 600, event: last }], 600);
  expect(groups.at(-1)?.entries).toEqual([last]);
  expect(groups.at(-1)?.mode).not.toBe("dot");
  expect(groups.at(-1)!.x + groups.at(-1)!.width / 2).toBe(600);
});

it("preserves the full first dividend label when its neighbour allows it", () => {
  const first = { ...cash(t("2026-12-10T01:00Z")), value: 0.25 };
  const next = cash(t("2026-12-17T01:00Z"));
  const rows = [{ x: 1, event: first }, { x: 160, event: next }];
  const [edge, middle] = eventGroups(rows, 250);
  expect(edge).toEqual({ x: 40, width: 80, mode: "full", entries: [first] });
  expect(edge!.x + edge!.width / 2).toBeLessThan(middle!.x - middle!.width / 2);
  expect(eventGroups(rows, 250, true)[0]!.mode).toBe("dot");
  const cluster = eventGroups([rows[0]!, { x: 21, event: next }], 250)[0]!;
  expect(cluster.mode).toBe("dot");
  expect(cluster.entries).toEqual([first, next]);
});

it.each([
  ["9933.TW", 1.0190764, "除權 配股約 1.9%", "權 1.9%"],
  ["6488.TWO", 1.05, "除權 配股約 5%", "權 5%"],
  ["2330.TW", 2, "分割 ×2", "拆 ×2"],
  ["2330.TW", 0.1, "分割 ×0.1", "拆 ×0.1"],
  ["2330.TW", 0.001, "分割 ×<0.01", "拆 ×<0.01"],
  ["2330.TW", 1.5, "分割 ×1.5", "拆 ×1.5"],
  ["AAPL", 2, "分割 ×2", "拆 ×2"],
  ["AAPL", 1.0190764, "分割 ×1.02", "拆 ×1.02"],
] as const)("formats %s ratio %s without altering the raw split event", (symbol, value, full, short) => {
  const event = Object.freeze({ symbol, type: "split" as const, time: 1788829200, value });
  expect(corporateEventLabel(event)).toBe(full);
  expect(corporateEventLabel(event, "short")).toBe(short);
  expect(event).toMatchObject({ value, type: "split" });
});
