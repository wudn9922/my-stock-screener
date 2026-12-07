import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { SameTimeVolumeChip } from "../src/ui/SameTimeVolumeChip";
import { describe, expect, it, vi } from "vitest";
import { reconcileTwFiveMinuteVolume } from "../../supabase/functions/market-chart/tw-five-minute-volume";
import { normalizeYahooResponse } from "../src/market-data/YahooNormalizer";
import { sameTimeVolume } from "../src/market-data/SameTimeVolume";
import { volume, volumeSma, coloredVolume } from "../src/indicators/Volume";

const time = (clock: string) =>
  Date.parse("2026-12-07T" + clock + ":00+08:00") / 1000;
const name = "2454.TW";
function chart(
  volumes: number[],
  start: number,
  step: number,
  cap = 7_401_000,
  stamp = time("12:28"),
  symbol = name,
) {
  const prices = volumes.map(() => 100);
  return {
    chart: {
      result: [
        {
          meta: {
            symbol,
            currency: "TWD",
            exchangeTimezoneName: "Asia/Taipei",
            dataGranularity: step === 300 ? "5m" : "1m",
            regularMarketTime: stamp,
            regularMarketVolume: cap,
          },
          timestamp: volumes.map((_, i) => start + i * step),
          indicators: {
            quote: [
              {
                open: [...prices],
                high: [...prices],
                low: [...prices],
                close: [...prices],
                volume: volumes,
              },
            ],
          },
        },
      ],
    },
  };
}
const native = () => chart([41_645, 7_808_089, 93_836], time("12:05"), 300);
const output = (raw: unknown, now = time("12:30")) =>
  normalizeYahooResponse(raw, now, "5m", name);
const check = (raw: unknown) =>
  reconcileTwFiveMinuteVolume(raw, name, time("12:30"));

describe("Taiwan five-minute volume conflict attribution", () => {
  it("marks the single possible 2454 12:10 bar, retaining its native volume and every chart point", async () => {
    const raw = native(),
      original = structuredClone(raw),
      normalized = output(await check(raw));
    expect(raw).toEqual(original);
    expect(
      normalized.bars.map((b) => [b.time, b.volume, !!b.volumeSuspect]),
    ).toEqual([
      [time("12:05"), 41_645, false],
      [time("12:10"), 7_808_089, true],
      [time("12:15"), 93_836, false],
    ]);
    expect(normalized.missingVolumeAt).toBeUndefined();
    expect(normalized.source).toContain("12:10 量柱與同場累計量不符，疑似來源異常，保留原量");
    const points = coloredVolume(normalized.bars);
    expect(points.map((p) => p.value)).toEqual(
      original.chart.result[0].indicators.quote[0].volume,
    );
    expect(points[0].color).toBe(points[2].color);
    expect(points[1].color).not.toBe(points[0].color);
    expect(volume(normalized.bars)).toEqual(volumeSma(normalized.bars, 1));
  });
  it.each([
    [6, 6, 1],
    [9, 9, 9],
  ])(
    "retains all raw volumes, without attributing an ambiguous or non-localizable excess: %i/%i/%i",
    async (a, b, c) => {
      const raw = chart([a, b, c], time("12:05"), 300, 10);
      const result = output(await check(raw));
      expect(result.bars.map((b) => b.volume)).toEqual([a, b, c]);
      expect(result.bars.some((b) => b.volumeSuspect || b.volumeUnknown)).toBe(
        false,
      );
      expect(result.source).toContain("無法定位單一量柱");
      expect(result.volumeConflictDates).toEqual(["2026-12-07"]);
    },
  );
  it("excludes the conflicted date on either side of the ratio, including an ambiguous conflict; unaffected sessions retain the ratio", async () => {
    const r = output(await check(chart([6, 6, 1], time("12:05"), 300, 10)));
    const start = time("09:00");
    for (const [days, blocked] of [
      [[-3, 0], true],
      [[0, 1], true],
      [[1, 2], false],
    ] as const) {
      const bars = days.map((days) => ({
        ...r.bars[0]!,
        time: start + days * 86400,
        volume: 42,
      }));
      const now = bars[1].time + 300;
      const ratio = sameTimeVolume({ ...r, bars, asOf: now }, name, now);
      if (blocked)
        expect(ratio).toMatchObject({
          status: "unavailable",
          volumeUnverified: true,
          reason: expect.stringContaining("2026-12-07"),
        });
      else expect(ratio).toMatchObject({ status: "ok", ratio: 1 });
    }
  });
  it("only uses the complete, on-grid covered prefix; keeps forming and later bars, and accepts equality to the bound", async () => {
    const raw = chart([7, 2, 20, 300], time("12:05"), 300, 5, time("12:17"));
    const out = output(await check(raw));
    expect(out.bars.map((b) => [b.volume, !!b.volumeSuspect])).toEqual([
      [7, true],
      [2, false],
      [20, false],
      [300, false],
    ]);
    // 7 + 2 after removing 2 is exactly the cap, so there are two candidates, not one.
    raw.chart.result[0].meta.regularMarketVolume = 7;
    expect(output(await check(raw)).bars.some((b) => b.volumeSuspect)).toBe(
      false,
    );
    const badPrice = native();
    badPrice.chart.result[0].indicators.quote[0].high[1] = 1;
    expect(await check(badPrice)).toBeNull();
    raw.chart.result[0].timestamp[1] = raw.chart.result[0].timestamp[0];
    expect(await check(raw)).toBeNull();
  });
});
it("large-but-possible prints, forming buckets, other symbols and unaligned clocks never trigger a daily lookup", async () => {
  const lookup = vi.fn(async () => null);
  for (const [raw, symbol] of [
    [chart([8_000_000], time("12:10"), 300, 9_000_000), name],
    [chart([8_000_000], time("12:10"), 300, 7_401_000, time("12:14")), name],
    [
      chart([8_000_000], time("12:10"), 300, 7_401_000, time("12:28") - 86400),
      name,
    ],
    [chart([8_000_000], time("12:10"), 300, 7_401_000, time("12:35")), name],
    [chart([8_000_000], time("12:10") + 90, 300), name],
    [chart([8_000_000], time("12:10"), 300, Number.NaN), name],
    [native(), "2327.TW"],
    [native(), "^TWII"],
    [native(), "AAPL"],
  ] as const)
    expect(
      await reconcileTwFiveMinuteVolume(raw, symbol, time("12:30"), lookup),
    ).toBeNull();
  expect(lookup).not.toHaveBeenCalled();
});

it("uses historical daily volume after rollover, not a previous day's total for today's bars", async () => {
  const raw = native(),
    tomorrow = time("12:28") + 86400;
  raw.chart.result[0].meta.regularMarketTime = tomorrow;
  const d = chart([7_401_000], time("09:00"), 300, 1_000, tomorrow);
  d.chart.result[0].meta.dataGranularity = "1d";
  const history = vi.fn(async () => d);
  const data = await reconcileTwFiveMinuteVolume(raw, name, tomorrow, history);
  expect(history).toHaveBeenCalledOnce();
  expect(output(data, tomorrow).bars.map((b) => !!b.volumeSuspect)).toEqual([
    false,
    true,
    false,
  ]);
  d.chart.result[0].indicators.quote[0].volume = [15_000_000];
  expect(
    await reconcileTwFiveMinuteVolume(raw, name, tomorrow, history),
  ).toBeNull();
});

it("doesn't invent volume if a previously deployed Edge actually sent unknown volumes", () => {
  const raw = native();
  Object.assign(raw.chart.result[0].meta, {
    atlasFiveMinuteVolumes: [
      { session: time("09:00"), restored: 0, unknown: 1 },
    ],
  });
  Object.assign(raw.chart.result[0].indicators.quote[0].volume, { 1: null });
  const r = output(raw);
  expect(r.bars[1].volumeUnknown).toBe(true);
  expect(coloredVolume(r.bars).map((p) => p.value)).toEqual([41_645, 93_836]);
  expect(r.missingVolumeAt).toEqual([time("12:10")]);
});

it("explains the conflict in the legend without fabricating a ratio", () => {
  const text = renderToStaticMarkup(
    createElement(SameTimeVolumeChip, {
      symbol: name,
      indexVolume: null,
      indexVolumeMissing: false,
      ratio: {
        status: "unavailable",
        reason:
          "2026-12-07 分 K 加總與同場累計不符，保留原量，不計該日同時間量比",
        volumeUnverified: true,
      },
    }),
  );
  expect(text).toContain("分時成交量待查，暫不計算量比");
  expect(text).toContain("2026-12-07");
  expect(text).not.toContain("0 股");
});
