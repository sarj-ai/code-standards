import stylelint, { type Rule } from "stylelint";
import type { AtRule, Declaration, Node as PostcssNode, Rule as PostcssRule } from "postcss";
import { ident, parse, walk, type Value } from "@eslint/css-tree";

const SHORTHAND_RESET_NAME = "@sarj/no-modern-shorthand-reset";
const UNSAFE_OUTLINE_NAME = "@sarj/no-unsafe-outline-none";
const REDUCED_MOTION_NAME = "@sarj/require-reduced-motion-guard";
const DOCS_URL =
  "https://github.com/sarj-ai/code-standards/tree/main/plugins/sarj-skills/skills/lint-rule-generator/references/modern-web-guidance.md";

const INITIAL: ReadonlySet<string> = new Set([
  "auto",
  "normal",
  "normal normal",
  "initial",
  "unset",
]);
const UNKNOWN: ReadonlySet<string> = new Set(["inherit", "revert", "revert-layer", "revert-rule"]);
const SHORTHANDS: ReadonlyMap<string, string> = new Map([
  ["transition-behavior", "transition"],
  ["animation-timeline", "animation"],
  ["animation-range", "animation"],
  ["animation-range-start", "animation"],
  ["animation-range-end", "animation"],
]);

const ZERO_OR_NONE: ReadonlySet<string> = new Set(["none", "0", "0px"]);
const REDUCED_MOTION_RE = /prefers-reduced-motion\s*:\s*reduce/i;
const ANY_REDUCED_MOTION_RE = /prefers-reduced-motion/i;
const INFINITE_ANIMATION_RE = /\binfinite\b/i;
const SAFE_NOT_FOCUS_VISIBLE_RE = /:not\(\s*:focus-visible\s*\)/i;
const FOCUS_VISIBLE_PSEUDO_RE = /:focus-visible\b/i;
const STRIP_FOCUS_PSEUDO_RE = /:(?:focus-visible|focus-within|focus|active)\b/gi;

function keyword(name: string): string {
  return (name.includes("\\") ? ident.decode(name) : name).toLowerCase();
}

function restores(property: string, later: string): boolean {
  return (
    later === property || (property.startsWith("animation-range-") && later === "animation-range")
  );
}

function resetBy(
  property: string,
  longhand: Declaration,
  shorthand: Declaration,
  declarations: readonly Declaration[],
): boolean {
  if (longhand.important && !shorthand.important) return false;
  const index = declarations.indexOf(shorthand);
  if (index < declarations.indexOf(longhand) || keyword(shorthand.value.trim()) === "none" || INITIAL.has(keyword(longhand.value.trim()))) return false;
  const shortValue = knownValue(shorthand.value);
  const longValue = knownValue(longhand.value);
  if (!shortValue || !longValue || (property === "transition-behavior"
      ? !losesDiscreteBehavior(longValue, shortValue)
      : initialList(property, longValue))) return false;
  const later = declarations.slice(index + 1);
  if (later.some(
      (declaration) =>
        restores(property, keyword(declaration.prop)) &&
        (!shorthand.important || declaration.important),
    ) || property === "animation-range" &&
    ["animation-range-start", "animation-range-end"].every((endpoint) =>
      later.some(
        (declaration) =>
          keyword(declaration.prop) === endpoint && (!shorthand.important || declaration.important),
      ),
    )) return false;
  return true;
}

function losesDiscreteBehavior(longhand: Value, shorthand: Value): boolean {
  const previous = discreteBehaviors(longhand);
  if (!previous.includes(true)) return false;
  let index = 0;
  let discrete = false;
  for (const node of shorthand.children) {
    if (node.type === "Operator" && node.value === ",") {
      if (previous[index] && !discrete) return true;
      index = (index + 1) % previous.length;
      discrete = false;
    } else if (node.type === "Identifier" && keyword(node.name) === "allow-discrete") {
      discrete = true;
    }
  }
  return previous[index] === true && !discrete;
}

function discreteBehaviors(longhand: Value): boolean[] {
  const behaviors: boolean[] = [];
  let expectBehavior = true;
  for (const node of longhand.children) {
    if (expectBehavior) {
      if (node.type !== "Identifier") return [];
      const behavior = keyword(node.name);
      if (behavior !== "normal" && behavior !== "allow-discrete") return [];
      behaviors.push(behavior === "allow-discrete");
    } else if (node.type !== "Operator" || node.value !== ",") {
      return [];
    }
    expectBehavior = !expectBehavior;
  }
  return expectBehavior ? [] : behaviors;
}

function initialList(property: string, value: Value): boolean {
  const initial = property === "animation-timeline" ? "auto" : "normal";
  const limit = property === "animation-range" ? 2 : 1;
  let components = 0;
  for (const node of value.children) {
    if (node.type === "Operator" && node.value === "," && components > 0) {
      components = 0;
    } else if (node.type === "Identifier" && keyword(node.name) === initial && components < limit) {
      components += 1;
    } else {
      return false;
    }
  }
  return components > 0;
}

function knownValue(value: string): Value | undefined {
  if (UNKNOWN.has(keyword(value.trim()))) return undefined;
  try {
    const parsed = parse(value, { context: "value" });
    if (parsed.type !== "Value") return undefined;
    let substituted = false;
    walk(parsed, (node) => {
      if (node.type === "Function" && ["var", "env"].includes(keyword(node.name)))
        substituted = true;
    });
    return substituted ? undefined : parsed;
  } catch {
    return undefined;
  }
}

const shorthandResetRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, SHORTHAND_RESET_NAME, { actual: enabled })) return;
  root.walkRules((block) => {
    const declarations = block.nodes.filter((node) => node.type === "decl");
    const effective = new Map<string, Declaration>();
    for (const declaration of declarations) {
      const property = keyword(declaration.prop);
      const previous = effective.get(property);
      if (!previous?.important || declaration.important) effective.set(property, declaration);
    }
    const reported = new Set<Declaration>();
    for (const [property, longhand] of effective) {
      const shorthand = SHORTHANDS.get(property);
      const reset = shorthand === undefined ? undefined : effective.get(shorthand);
      if (
        reset === undefined ||
        reported.has(reset) ||
        !resetBy(property, longhand, reset, declarations)
      )
        continue;
      reported.add(reset);
      stylelint.utils.report({
        ruleName: SHORTHAND_RESET_NAME,
        result,
        node: reset,
        word: reset.prop,
        message: `${reset.prop} resets ${longhand.prop}. Put the intended longhand after the shorthand.`,
      });
    }
  });
};
shorthandResetRule.ruleName = SHORTHAND_RESET_NAME;
shorthandResetRule.messages = { reset: "A later shorthand resets a modern longhand." };
shorthandResetRule.meta = { url: DOCS_URL };

function isOutlineSuppression(declaration: Declaration): boolean {
  const value = declaration.value.trim().toLowerCase();
  switch (keyword(declaration.prop)) {
    case "outline":
      return ZERO_OR_NONE.has(value);
    case "outline-style":
      return value === "none";
    case "outline-width":
      return value === "0" || value === "0px";
    default:
      return false;
  }
}

function hasVisibleFocusReplacement(declarations: readonly Declaration[]): boolean {
  return declarations.some(isVisibleFocusDeclaration);
}

function isVisibleFocusDeclaration(declaration: Declaration): boolean {
  const property = keyword(declaration.prop);
  const value = declaration.value.trim().toLowerCase();
  if (property.startsWith("--tw-ring")) return true;
  switch (property) {
    case "box-shadow":
      return value !== "none" && value !== "0";
    case "border":
    case "border-color":
    case "border-width":
    case "border-style":
      return !ZERO_OR_NONE.has(value);
    case "background":
    case "background-color":
      return value !== "none" && value !== "transparent";
    case "text-decoration":
    case "text-decoration-line":
      return value !== "none";
    default:
      return false;
  }
}

function selectorBases(selector: string): readonly string[] {
  return selector
    .split(",")
    .map((part) => part.replace(STRIP_FOCUS_PSEUDO_RE, "").trim())
    .filter((part) => part.length > 0);
}

function hasFocusVisibleOutline(block: PostcssRule): boolean {
  const declarations = block.nodes.filter((node) => node.type === "decl");
  if (declarations.length === 0) return false;
  return !declarations.some(isOutlineSuppression) || hasVisibleFocusReplacement(declarations);
}

const unsafeOutlineRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, UNSAFE_OUTLINE_NAME, { actual: enabled })) return;
  const focusVisibleBases = new Set<string>();
  root.walkRules((block) => {
    if (FOCUS_VISIBLE_PSEUDO_RE.test(block.selector) && hasFocusVisibleOutline(block)) {
      for (const base of selectorBases(block.selector)) focusVisibleBases.add(base);
    }
  });
  root.walkRules((block) => {
    if (SAFE_NOT_FOCUS_VISIBLE_RE.test(block.selector)) return;
    const declarations = block.nodes.filter((node) => node.type === "decl");
    const suppressions = declarations.filter(isOutlineSuppression);
    if (suppressions.length === 0 || hasVisibleFocusReplacement(declarations)) return;
    const bases = selectorBases(block.selector);
    if (bases.length > 0 && bases.every((base) => focusVisibleBases.has(base))) return;
    for (const declaration of suppressions) {
      stylelint.utils.report({
        ruleName: UNSAFE_OUTLINE_NAME,
        result,
        node: declaration,
        word: declaration.prop,
        message: `Avoid removing focus outlines with '${declaration.prop}: ${declaration.value}' without a visible focus-visible replacement (box-shadow, border, or :focus-visible rule).`,
      });
    }
  });
};
unsafeOutlineRule.ruleName = UNSAFE_OUTLINE_NAME;
unsafeOutlineRule.messages = {
  unsafe: "Avoid removing focus outlines without a visible focus-visible replacement.",
};
unsafeOutlineRule.meta = { url: DOCS_URL };

function hasReducedMotionAncestor(node: PostcssNode): boolean {
  let current = node.parent;
  while (current !== undefined) {
    if (
      current.type === "atrule" &&
      keyword((current as AtRule).name) === "media" &&
      ANY_REDUCED_MOTION_RE.test((current as AtRule).params)
    )
      return true;
    current = current.parent;
  }
  return false;
}

const reducedMotionRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, REDUCED_MOTION_NAME, { actual: enabled })) return;
  let hasGlobalGuard = false;
  root.walkAtRules(/^media$/i, (atRule) => {
    if (REDUCED_MOTION_RE.test(atRule.params)) hasGlobalGuard = true;
  });
  if (hasGlobalGuard) return;

  root.walkAtRules(/^keyframes$/i, (atRule) => {
    if (hasReducedMotionAncestor(atRule)) return;
    stylelint.utils.report({
      ruleName: REDUCED_MOTION_NAME,
      result,
      node: atRule,
      word: atRule.params,
      message: `Custom @keyframes '${atRule.params}' has no '@media (prefers-reduced-motion: reduce)' guard in this stylesheet.`,
    });
  });

  root.walkDecls(/^animation$/i, (declaration) => {
    if (
      !INFINITE_ANIMATION_RE.test(declaration.value) ||
      keyword(declaration.value.trim()) === "none" ||
      hasReducedMotionAncestor(declaration)
    )
      return;
    stylelint.utils.report({
      ruleName: REDUCED_MOTION_NAME,
      result,
      node: declaration,
      word: declaration.prop,
      message: `Infinite animation '${declaration.value}' has no '@media (prefers-reduced-motion: reduce)' guard in this stylesheet.`,
    });
  });
};
reducedMotionRule.ruleName = REDUCED_MOTION_NAME;
reducedMotionRule.messages = {
  missingGuard: "Pair custom @keyframes or infinite animations with a prefers-reduced-motion media query.",
};
reducedMotionRule.meta = { url: DOCS_URL };

export default [
  stylelint.createPlugin(SHORTHAND_RESET_NAME, shorthandResetRule),
  stylelint.createPlugin(UNSAFE_OUTLINE_NAME, unsafeOutlineRule),
  stylelint.createPlugin(REDUCED_MOTION_NAME, reducedMotionRule),
];
