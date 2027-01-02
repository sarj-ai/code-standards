/** @fileoverview test-vocabulary — the modifiers and matchers of Vitest and Jest. */

export const EQUALITY_MATCHERS: ReadonlySet<string> = new Set(["toBe", "toEqual", "toStrictEqual"]);
export const EXPECT_MODIFIERS: ReadonlySet<string> = new Set(["not", "rejects", "resolves"]);
export const TEST_MODIFIERS: ReadonlySet<string> = new Set(["concurrent", "fails", "only", "sequential", "skip"]);
export const TEST_RUN_MODIFIERS: ReadonlySet<string> = new Set(["only", "skip", "concurrent", "sequential"]);
