import type { CssNode } from "@eslint/css-tree";
import stylelint, { type Rule } from "stylelint";
import type { Declaration } from "postcss";

import { parseCssValue } from "./stylelint-line-height.js";

export const LAYOUT_ANIMATION_NAME = "@sarj/no-layout-animation";

const POSITION_LAYOUT_PROPERTIES: ReadonlySet<string> = new Set([
  "top",
  "right",
  "bottom",
  "left",
  "inset",
  "inset-inline",
  "inset-inline-start",
  "inset-inline-end",
  "inset-block",
  "inset-block-start",
  "inset-block-end",
]);

const TRANSITION_LAYOUT_PROPERTIES: ReadonlySet<string> = new Set([
  ...POSITION_LAYOUT_PROPERTIES,
  "margin",
  "margin-top",
  "margin-right",
  "margin-bottom",
  "margin-left",
  "margin-inline",
  "margin-inline-start",
  "margin-inline-end",
  "margin-block",
  "margin-block-start",
  "margin-block-end",
  "padding",
  "padding-top",
  "padding-right",
  "padding-bottom",
  "padding-left",
  "padding-inline",
  "padding-inline-start",
  "padding-inline-end",
  "padding-block",
  "padding-block-start",
  "padding-block-end",
]);

const TIME_UNITS: ReadonlySet<string> = new Set(["s", "ms"]);
const KEYFRAMES_AT_RULE_RE = /^(?:-[a-z]+-)?keyframes$/iu;

export function createLayoutAnimationRule(docsUrl: string): Rule {
  const layoutAnimationRule: Rule = (enabled) => (root, result) => {
    if (!stylelint.utils.validateOptions(result, LAYOUT_ANIMATION_NAME, { actual: enabled })) {
      return;
    }

    root.walkDecls((declaration) => {
      const prop = declaration.prop.trim().toLowerCase();
      if (prop.startsWith("--")) return;

      const offending =
        prop === "transition"
          ? transitionShorthandLayoutProperties(declaration.value)
          : prop === "transition-property" && !hasZeroTransitionDuration(declaration)
            ? transitionPropertyLayoutProperties(declaration.value)
            : [];
      const [first] = offending;
      if (first === undefined) return;
      const list = offending.map((name) => `'${name}'`).join(", ");
      const noun = offending.length === 1 ? "property" : "properties";

      stylelint.utils.report({
        ruleName: LAYOUT_ANIMATION_NAME,
        result,
        node: declaration,
        word: first,
        message: `Avoid transitioning layout ${noun} ${list}; animate compositor-friendly 'transform' or 'translate' instead.`,
      });
    });

    root.walkAtRules(KEYFRAMES_AT_RULE_RE, (atRule) => {
      const reported = new Set<string>();
      const keyframeName = atRule.params.trim();
      atRule.walkDecls((declaration) => {
        const prop = declaration.prop.trim().toLowerCase();
        if (!POSITION_LAYOUT_PROPERTIES.has(prop) || reported.has(prop)) return;
        reported.add(prop);

        stylelint.utils.report({
          ruleName: LAYOUT_ANIMATION_NAME,
          result,
          node: declaration,
          word: declaration.prop,
          message: `Avoid animating layout property '${prop}' in @keyframes '${keyframeName}'; animate compositor-friendly 'transform' or 'translate' instead.`,
        });
      });
    });
  };

  layoutAnimationRule.ruleName = LAYOUT_ANIMATION_NAME;
  layoutAnimationRule.messages = {
    layout:
      "Avoid animating layout-affecting positioning or spacing properties; animate 'transform' or 'translate' instead.",
  };
  layoutAnimationRule.meta = { url: docsUrl };
  return layoutAnimationRule;
}

function splitCommaLayers(nodes: readonly CssNode[]): readonly (readonly CssNode[])[] {
  const layers: CssNode[][] = [];
  let current: CssNode[] = [];
  for (const node of nodes) {
    if (node.type === "WhiteSpace") continue;
    if (node.type === "Operator" && node.value === ",") {
      if (current.length > 0) layers.push(current);
      current = [];
      continue;
    }
    current.push(node);
  }
  if (current.length > 0) layers.push(current);
  return layers;
}

function transitionShorthandLayoutProperties(rawValue: string): readonly string[] {
  const parsed = parseCssValue(rawValue);
  if (parsed === null) return [];
  const offending: string[] = [];
  const seen = new Set<string>();
  for (const layer of splitCommaLayers([...parsed.children])) {
    const firstTime = layer.find(
      (node) => node.type === "Dimension" && TIME_UNITS.has(node.unit.toLowerCase()),
    );
    if (firstTime?.type === "Dimension" && Number(firstTime.value) === 0) continue;

    for (const node of layer) {
      if (node.type !== "Identifier") continue;
      const name = node.name.toLowerCase();
      if (TRANSITION_LAYOUT_PROPERTIES.has(name) && !seen.has(name)) {
        seen.add(name);
        offending.push(name);
      }
    }
  }
  return offending;
}

function transitionPropertyLayoutProperties(rawValue: string): readonly string[] {
  const parsed = parseCssValue(rawValue);
  if (parsed === null) return [];
  const offending: string[] = [];
  const seen = new Set<string>();
  for (const layer of splitCommaLayers([...parsed.children])) {
    for (const node of layer) {
      if (node.type !== "Identifier") continue;
      const name = node.name.toLowerCase();
      if (TRANSITION_LAYOUT_PROPERTIES.has(name) && !seen.has(name)) {
        seen.add(name);
        offending.push(name);
      }
    }
  }
  return offending;
}

function hasZeroTransitionDuration(declaration: Declaration): boolean {
  const parent = declaration.parent;
  if (parent === undefined || !("nodes" in parent) || !Array.isArray(parent.nodes)) return false;
  let lastDuration: Declaration | undefined;
  for (const sibling of parent.nodes) {
    if (sibling.type === "decl" && sibling.prop.trim().toLowerCase() === "transition-duration") {
      lastDuration = sibling;
    }
  }
  if (lastDuration === undefined) return false;
  const parsed = parseCssValue(lastDuration.value);
  if (parsed === null) return false;
  const layers = splitCommaLayers([...parsed.children]);
  if (layers.length === 0) return false;
  return layers.every((layer) => {
    const [token, extra] = layer;
    return (
      token !== undefined &&
      extra === undefined &&
      token.type === "Dimension" &&
      TIME_UNITS.has(token.unit.toLowerCase()) &&
      Number(token.value) === 0
    );
  });
}
