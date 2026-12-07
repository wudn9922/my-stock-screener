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
                open: prices,
                high: prices,
                low: prices,
                close: prices,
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
describe("Taiwan volume: plausible cells alone do not prove a five-minute total", () => {
  it("reconciles the 2454 12:10 shape from complete minute observations; never substitutes the session total or guesses", async () => {
    const raw = native(),
      witness = chart(
        [10, 20, 30, 40, 50, 100, 200, 300, 400, 500, 1, 2, 3, 4, 5],
        time("12:05"),
        60,
      );
    const checked = await reconcileTwFiveMinuteVolume(
      raw,
      name,
      time("12:30"),
      async () => witness,
    );
    const bars = normalizeYahooResponse(checked, time("12:30"), "5m", name);
    expect(bars.bars.map((b) => b.volume)).toEqual([150, 1500, 15]);
    expect(bars.source).toContain("3 根以分鐘量重算");
    expect(raw.chart.result[0].indicators.quote[0].volume[1]).toBe(7_808_089);
  });
  it("keeps OHLC and omits unknown points instead of drawing/calling them zero or computing a ratio from earlier sessions", async () => {
    const checked = await reconcileTwFiveMinuteVolume(
      native(),
      name,
      time("12:30"),
      async () => null,
    );
    const bars = normalizeYahooResponse(checked, time("12:30"), "5m", name);
    expect(bars.bars).toHaveLength(3);
    expect(bars.bars.every((b) => b.close === 100 && b.volumeUnknown)).toBe(
      true,
    );
    expect(bars.missingVolumeAt).toEqual(bars.bars.map((b) => b.time));
    expect(coloredVolume(bars.bars)).toEqual([]);
    expect(volume(bars.bars)).toEqual([]);
    expect(volumeSma(bars.bars, 1)).toEqual([]);
    const testBars = [3, 1].map((days) => ({
      ...bars.bars[0]!,
      time: time("09:00") - days * 86400,
      volume: 123,
      volumeUnknown: undefined,
    }));
    const today = { ...bars.bars[0]!, time: time("09:00") };
    expect(
      sameTimeVolume(
        { ...bars, bars: [...testBars, today], missingVolumeAt: [today.time] },
        name,
        time("12:30"),
      ),
    ).toMatchObject({ status: "unavailable" });
  });
  it("large-but-possible genuine blocks, forming buckets, other symbols and unaligned clocks never trigger the minute lookup", async () => {
    const lookup = vi.fn(async () => null);
    for (const [raw, symbol] of [
      [chart([8_000_000], time("12:10"), 300, 9_000_000), name],
      [chart([8_000_000], time("12:10"), 300, 7_401_000, time("12:14")), name],
      [
        chart(
          [8_000_000],
          time("12:10"),
          300,
          7_401_000,
          time("12:28") - 86400,
        ),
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
  it("requires five distinct minutes, matching instrument/OHLC, and the independent volume series to fit the same cap", async () => {
    const raw = native();
    for (const witness of [
      chart([20, 30, 40, 50], time("12:10"), 60),
      chart(
        [2_000_000, 2_000_000, 2_000_000, 2_000_000, 10],
        time("12:10"),
        60,
      ),
      chart([0, 0, 0, 0, 0], time("12:10"), 60, 100, time("12:28"), "2327.TW"),
    ]) {
      expect(
        normalizeYahooResponse(
          await reconcileTwFiveMinuteVolume(
            raw,
            name,
            time("12:30"),
            async () => witness,
          ),
          time("12:30"),
          "5m",
          name,
        ).bars[1]?.volumeUnknown,
      ).toBe(true);
    }
    const witness = chart([0, 0, 0, 0, 0], time("12:10"), 60);
    const response = () =>
      reconcileTwFiveMinuteVolume(
        raw,
        name,
        time("12:30"),
        async () => witness,
      );
    expect(
      normalizeYahooResponse(await response(), time("12:30"), "5m", name)
        .bars[1],
    ).toMatchObject({ volume: 0 });
    expect(
      normalizeYahooResponse(await response(), time("12:30"), "5m", name)
        .bars[1]?.volumeUnknown,
    ).toBeUndefined();
    witness.chart.result[0].indicators.quote[0].high[2] = 110;
    expect(
      normalizeYahooResponse(await response(), time("12:30"), "5m", name)
        .bars[1]?.volumeUnknown,
    ).toBe(true);
  });
});

it("after daily rollover uses a completed native daily volume, never a previous day's cumulative for today's bars", async () => {
  const raw = native(),
    tomorrow = time("12:28") + 86400;
  raw.chart.result[0].meta.regularMarketTime = tomorrow;
  const d = chart([7_401_000], time("09:00"), 300, 1_000, tomorrow);
  d.chart.result[0].meta.dataGranularity = "1d";
  const finer = vi.fn(async () => null),
    history = vi.fn(async () => d);
  const data = await reconcileTwFiveMinuteVolume(
    raw,
    name,
    tomorrow,
    finer,
    history,
  );
  expect(history).toHaveBeenCalledTimes(1);
  expect(finer).toHaveBeenCalledTimes(1);
  expect(
    normalizeYahooResponse(data, tomorrow, "5m", name).bars.every(
      (b) => b.volumeUnknown,
    ),
  ).toBe(true);
  d.chart.result[0].indicators.quote[0].volume = [15_000_000];
  expect(
    await reconcileTwFiveMinuteVolume(raw, name, tomorrow, finer, history),
  ).toBeNull();
  expect(finer).toHaveBeenCalledTimes(1);
});

it("explains a held volume instead of presenting 0 shares or a huge multiple in the chart legend", () => {
  const text = renderToStaticMarkup(
    createElement(SameTimeVolumeChip, {
      symbol: name,
      indexVolume: null,
      indexVolumeMissing: false,
      ratio: {
        status: "unavailable",
        reason: "分時成交量待查證，暫不計算同期量比",
        volumeUnverified: true,
      },
    }),
  );
  expect(text).toContain("分時成交量待查，暫不計算量比");
  expect(text).not.toContain("0 股");
});

it("a confirmed discrepancy in the covered prefix cannot reject a newer or forming bucket", async () => {
  const raw = chart(
    [8_000_000, 20, 30],
    time("12:10"),
    300,
    7_401_000,
    time("12:18"),
  );
  const out = await reconcileTwFiveMinuteVolume(
    raw,
    name,
    time("12:25"),
    async () => null,
  );
  expect(
    normalizeYahooResponse(out, time("12:25"), "5m", name).bars.map((b) =>
      b.volumeUnknown ? null : b.volume,
    ),
  ).toEqual([null, 20, 30]);
});
