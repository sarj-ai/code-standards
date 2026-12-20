// vitest: shared-module-graph
import { describe, expect, it } from "vitest";

import { classTokens, tailwindBase, tailwindVariantPrefix } from "../../src/utils/tailwind.js";

describe("tailwindBase", () => {
  it.each([
    ["removes chained variants and a leading important marker", "hover:dark:!bg-red-500", "bg-red-500"],
    ["removes variant names containing digits and hyphens", "2xl:focus-visible:bg-red-500", "bg-red-500"],
    ["preserves colons inside arbitrary values", "hover:bg-[url(http://example.com/a:b)]", "bg-[url(http://example.com/a:b)]"],
  ])("%s", (_name, input, expected) => {
    expect(tailwindBase(input)).toBe(expected);
  });

  it("removes bracketed modern variants without splitting their colons", () => {
    expect(tailwindBase("supports-[selector(:has(*))]:data-[state=open]:bg-white")).toBe(
      "bg-white",
    );
    expect(tailwindVariantPrefix("[&>a:hover]:bg-white")).toBe("[&>a:hover]:");
  });
});

describe("classTokens", () => {
  it("splits all whitespace and removes empty tokens", () => {
    expect(classTokens("  bg-primary\n\ttext-foreground  ")).toEqual([
      "bg-primary",
      "text-foreground",
    ]);
  });
});
