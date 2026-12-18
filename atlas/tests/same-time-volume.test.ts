import { describe, expect, it } from "vitest";
import { sameTimeVolume } from "../src/market-data/SameTimeVolume";
import { MarketCalendarStore } from "../src/market-data/MarketCalendar";
import calendarFixture from "./fixtures/market-calendar.json";
import type { Bar, BarResult } from "../src/market-data/MarketDataProvider";
const t = (s: string) => Date.parse(s) / 1000;
const session = (start: string, count: number, volume: number): Bar[] =>
  Array.from({ length: count }, (_, i) => ({
    time: t(start) + i * 300,
    open: 10,
    high: 10,
    low: 10,
    close: 10,
    volume,
  }));
const result = (bars: Bar[], asOf: number): BarResult => ({
  bars,
  asOf,
  source: "fixture",
  session: "regular",
  delayed: true,
  adjusted: true,
  dataState: "delayed",
});
describe("same-session elapsed-time volume", () => {
  it("reports a lag beyond the forming bucket only during the same open session", () => {
    const now = t("2026-12-14T04:57:00Z");
    const bars = [...session("2026-12-11T01:00:00Z", 54, 100), ...session("2026-12-14T01:00:00Z", 44, 150)];
    const series = result(bars, now);
    expect(sameTimeVolume(series, "2317.TW", now)).toMatchObject({ cutoff: "12:40", delayMinutes: 17, ratio: 1.5 });
    for (const at of ["04:42", "05:30", "06:00"]) {
      expect(sameTimeVolume(series, "2317.TW", t(`2026-12-14T${at}:00Z`))).not.toHaveProperty("delayMinutes");
    }
  });
  it("compares completed buckets across a weekend and DST boundary, excluding the forming bucket and pre/post bars", () => {
    const bars = [
      ...session("2026-10-30T13:30:00Z", 78, 100),
      ...session("2026-11-02T14:30:00Z", 8, 200),
      ...session("2026-11-02T13:00:00Z", 1, 999999),
    ];
    const value = sameTimeVolume(
      result(bars, t("2026-11-02T15:07:00Z")),
      "AAPL",
      t("2026-11-02T15:07:00Z"),
    );
    expect(sameTimeVolume(result(bars, t("2026-11-02T15:07:00Z")), "BRK-B", t("2026-11-02T15:07:00Z"))).toHaveProperty("status", "ok");
    expect(sameTimeVolume(result(bars, t("2026-11-02T15:07:00Z")), "BTC-USD", t("2026-11-02T15:07:00Z"))).toHaveProperty("status", "unavailable");
    expect(value).toMatchObject({
      status: "ok",
      ratio: 2,
      cutoff: "10:05",
      currentVolume: 1400,
      previousVolume: 700,
      date: "2026-11-02",
      previousDate: "2026-10-30",
      stale: false,
    });
  });
  it("never counts or double-counts a :54 quote as a completed five-minute bucket", () => {
    const base=session("2026-12-10T14:30Z",3,100), day=session("2026-12-11T14:30Z",3,200);
    const print={...day[1]!,time:day[1]!.time+54,volume:999999};
    const now=day[2]!.time+300;
    expect(sameTimeVolume(result([...base,...day,print],now),"AAPL",now)).toMatchObject({status:"ok",currentVolume:600,previousVolume:300});
    expect(sameTimeVolume(result([...base,day[0]!,print,day[2]!],now),"NVDA",now)).toMatchObject({status:"unavailable"});
  });
  it("uses TW 09:00 exchange-local open and reports historical sessions on holidays", () => {
    const bars = [
      ...session("2026-10-29T01:00:00Z", 54, 3000),
      ...session("2026-10-30T01:00:00Z", 5, 1500),
    ];
    expect(
      sameTimeVolume(
        result(bars, t("2026-10-30T02:00Z")),
        "2330.TW",
        t("2026-11-01T02:00Z"),
      ),
    ).toMatchObject({ status: "ok", ratio: 0.5, cutoff: "09:25", stale: true });
  });
  it("refuses missing buckets, unknown volume, duplicate buckets, zero denominator and short prior sessions", () => {
    const old = session("2026-10-29T13:30Z", 6, 10),
      current = session("2026-10-30T13:30Z", 6, 20),
      at = t("2026-10-30T15:00Z");
    const check = (bars: Bar[], metadata = {}) =>
      sameTimeVolume({ ...result(bars, at), ...metadata }, "AAPL", at);
    expect(check([...old.slice(1), ...current])).toMatchObject({
      status: "unavailable",
      reason: expect.stringContaining("不完整"),
    });
    expect(
      check([...old, ...current], { missingVolumeAt: [old[2]!.time] }),
    ).toHaveProperty("status", "unavailable");
    expect(check([...old, ...current, current[0]!])).toHaveProperty(
      "status",
      "unavailable",
    );
    expect(
      check([...old.map((x) => ({ ...x, volume: 0 })), ...current]),
    ).toMatchObject({ reason: expect.stringContaining("為零") });
    expect(check([...old.slice(0, 3), ...current])).toHaveProperty(
      "status",
      "unavailable",
    );
    expect(check(current)).toHaveProperty("status", "unavailable");
    expect(
      check([...old, ...current], { dataState: "simulated" }),
    ).toHaveProperty("status", "unavailable");
  });
  it("covers indices with real intraday volume and hides those whose source has none", () => {
    const at = t("2026-11-19T02:32:00Z");
    const tw = (date: string, count: number, volume: number) => session(`${date}T01:00:00Z`, count, volume);
    expect(sameTimeVolume(result([...tw("2026-11-18", 54, 100), ...tw("2026-11-19", 18, 150)], at), "^TWII", at))
      .toMatchObject({ status: "ok", ratio: 1.5, cutoff: "10:30", stale: false });
    // Zero intraday volume (Yahoo's ^TWII today) is not a 0.00x ratio.
    expect(sameTimeVolume(result([...tw("2026-11-18", 54, 100), ...tw("2026-11-19", 18, 0)], at), "^TWII", at))
      .toHaveProperty("status", "unavailable");
    expect(sameTimeVolume(result([...tw("2026-11-18", 54, 0), ...tw("2026-11-19", 18, 0)], at), "^TWII", at))
      .toHaveProperty("status", "unavailable");
    const ny = t("2026-11-19T15:07:00Z");
    expect(sameTimeVolume(result([...session("2026-11-18T14:30:00Z", 78, 100), ...session("2026-11-19T14:30:00Z", 7, 50)], ny), "^GSPC", ny))
      .toMatchObject({ status: "ok", ratio: 0.5, cutoff: "10:05" });
  });
});

describe("previous-session date verification", () => {
  const now = t("2026-12-07T14:46:00Z");
  const earlier = session("2026-12-03T14:30:00Z", 3, 100);
  const previous = session("2026-12-04T14:30:00Z", 3, 200);
  const latest = session("2026-12-07T14:30:00Z", 3, 200);
  const load = async () => {
    const store = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    await store.ensure(now * 1000);
    return store;
  };
  it("uses Friday after the weekend; rejects a missing Friday, whether entire or partial", async () => {
    const calendar = await load();
    expect(sameTimeVolume(result([...earlier, ...previous, ...latest], now), "AAPL", now, calendar))
      .toMatchObject({ status: "ok", ratio: 1, previousDate: "2026-12-04", previousSessionVerified: true });
    expect(sameTimeVolume(result([...earlier, ...latest], now), "AAPL", now, calendar))
      .toMatchObject({ status: "unavailable", reason: expect.stringContaining("2026-12-04") });
    expect(sameTimeVolume(result([...earlier, ...previous.slice(1), ...latest], now), "AAPL", now, calendar))
      .toMatchObject({ status: "unavailable", reason: expect.stringContaining("不完整") });
  });
  it("marks an unknown calendar fallback, and refuses a reported bar on a confirmed holiday", async () => {
    const calendar = await load();
    const blank = new MarketCalendarStore();
    expect(sameTimeVolume(result([...earlier, ...latest], now), "AAPL", now, blank))
      .toMatchObject({ status: "ok", ratio: 2, previousDate: "2026-12-03", previousSessionVerified: false });
    const holiday = t("2026-12-25T15:00:00Z");
    expect(sameTimeVolume(result([...session("2026-12-24T14:30:00Z", 3, 50),
      ...session("2026-12-25T14:30:00Z", 3, 100)], holiday), "AAPL", holiday, calendar))
      .toMatchObject({ status: "unavailable", reason: expect.stringContaining("休市") });
  });
  it("keeps historical display stale and never picks a later session than the bars", async () => {
    const calendar = await load();
    expect(sameTimeVolume(result([...earlier, ...previous], now - 72 * 3600), "AAPL", now, calendar))
      .toMatchObject({ status: "ok", date: "2026-12-04", previousDate: "2026-12-03", stale: true });
  });
});

it("does not use an older volume-conflicted day when the verified TW comparator is missing", () => {
  const now = t("2026-12-07T02:30:00Z");
  const earlier = session("2026-12-03T01:00:00Z", 3, 100);
  const current = session("2026-12-07T01:00:00Z", 3, 200);
  const calendar = {
    session: () => undefined,
    recentSessions: () => ["2026-12-04", "2026-12-07"],
  };
  const bars = result([...earlier, ...current], now);
  expect(sameTimeVolume({ ...bars, volumeConflictDates: ["2026-12-03"] }, "2454.TW", now, calendar))
    .toMatchObject({ status: "unavailable", reason: expect.stringContaining("前一交易日 2026-12-04 缺少") });
  expect(sameTimeVolume({ ...bars, volumeConflictDates: ["2026-12-07"] }, "2454.TW", now, calendar))
    .toMatchObject({ status: "unavailable", volumeUnverified: true, reason: expect.stringContaining("2026-12-07 分 K") });
});



it("refuses a later full-day comparison rather than taking after-hours bars from the previous half-day", async () => {
  const previousOpen = t("2026-11-27T14:30:00Z"), nextOpen = t("2026-11-30T14:30:00Z");
  const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
  await calendar.ensure(nextOpen * 1000);
  const previous = session("2026-11-27T14:30:00Z", 43, 100);
  const last = previous.at(-1)!;
  expect(last.time).toBe(previousOpen + 42 * 300);
  expect(calendar.sessionForDate("US", "2026-11-27")?.close).toBe(last.time);
  last.volume = 8_000;
  const next = session("2026-11-30T14:30:00Z", 43, 100);
  const at = nextOpen + 43 * 300;
  expect(sameTimeVolume(result([...previous, ...next], at), "NVDA", at, calendar))
    .toMatchObject({ status: "unavailable", reason: expect.stringContaining("提早收盤") });
  expect(sameTimeVolume(result([...previous, ...next.slice(0, -1)], at), "NVDA", at, calendar))
    .toMatchObject({ status: "ok", currentVolume: 4_200, previousVolume: 4_200, cutoff: "13:00" });
});
