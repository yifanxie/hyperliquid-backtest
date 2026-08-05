import { describe, expect, it } from "vitest";
import { formatDecimal, utc } from "./api";

describe("display helpers", () => {
  it("rounds decimal strings to four places with half-up semantics", () => {
    expect(formatDecimal("1.23445")).toBe("1.2345");
    expect(formatDecimal("-1.23445")).toBe("-1.2345");
  });

  it("renders millisecond timestamps in UTC", () => {
    expect(utc(Date.UTC(2026, 0, 1, 0, 0, 0))).toBe("2026-01-01T00:00:00Z");
  });
});
