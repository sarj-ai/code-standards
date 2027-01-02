// vitest: shared-module-graph
import { describe, expect, it } from "vitest";

import { hasSideEffect } from "../../src/utils/has-side-effect.js";
import { probe } from "./_probe.js";

const sideEffectOf = (expression: string): boolean | undefined =>
  probe(`(${expression});`, ({ sourceCode }) => {
    const [statement] = sourceCode.ast.body;
    return statement?.type === "ExpressionStatement" ? hasSideEffect(statement.expression, sourceCode) : undefined;
  });

describe("hasSideEffect", () => {
  it.each(["log`fail`", "(log`fail`, null)", "fn()"])("treats %s as having a side effect", (expression) => {
    expect(sideEffectOf(expression)).toBe(true);
  });

  it.each(["`plain`", "null", "[1, 2]", "{ a: 1 }"])("treats %s as pure", (expression) => {
    expect(sideEffectOf(expression)).toBe(false);
  });
});
