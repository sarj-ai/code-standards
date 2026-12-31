// vitest: shared-module-graph
import { describe, expect, it } from "vitest";

import { staticValue } from "../../src/utils/static-string.js";
import { probe } from "./_probe.js";

const valueOf = (expression: string): unknown =>
  probe(`(${expression});`, ({ sourceCode }) => {
    const [statement] = sourceCode.ast.body;
    return statement?.type === "ExpressionStatement" ? staticValue(statement.expression) : undefined;
  });

describe("staticValue folds operators over literals", () => {
  it.each([
    ["24 * 60", 1440],
    ["2n ** 10n", 1024n],
    ['+"10"', 10],
  ])("gives the value of %s", (expression, value) => {
    expect(valueOf(expression)).toEqual({ value });
  });

  it.each(["2n ** 99_999_999_999n", "1n / 0n", "1n + 1", "+1n"])("has no value for %s, which throws", (expression) => {
    expect(valueOf(expression)).toBeNull();
  });
});
