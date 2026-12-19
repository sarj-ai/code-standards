import stylelint, { type Rule } from "stylelint";
import type { AtRule, Declaration, Node as PostcssNode, Rule as PostcssRule } from "postcss";
import { ident, parse, walk, type Value } from "@eslint/css-tree";

const SHORTHAND_RESET_NAME = "@sarj/no-modern-shorthand-reset";
const UNSAFE_OUTLINE_NAME = "@sarj/no-unsafe-outline-none";
const REDUCED_MOTION_NAME = "@sarj/require-reduced-motion-guard";
const LITERAL_COLOR_NAME = "@sarj/no-literal-color-outside-token";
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
const ZERO_LENGTH_RE = /^0+(?:\.0+)?(?:[a-z%]+)?$/i;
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
      return isZeroOrNoneOutline(value);
    case "outline-style":
      return value === "none";
    case "outline-width":
      return ZERO_LENGTH_RE.test(value);
    default:
      return false;
  }
}

function isZeroOrNoneOutline(value: string): boolean {
  const tokens = value.split(/\s+/u).filter((token) => token.length > 0);
  return tokens.length > 0 && tokens.every((token) => token === "none" || ZERO_LENGTH_RE.test(token));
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

  root.walkDecls(/^animation(?:-iteration-count)?$/i, (declaration) => {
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

const NAMED_COLORS: ReadonlySet<string> = new Set(
  (
    "aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown burlywood " +
    "cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray " +
    "darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen " +
    "darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue " +
    "firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew " +
    "hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan " +
    "lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray " +
    "lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue " +
    "mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred " +
    "midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid " +
    "palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple " +
    "rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue " +
    "slateblue slategray slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white " +
    "whitesmoke yellow yellowgreen"
  ).split(" "),
);
const COLOR_FUNCTIONS: ReadonlySet<string> = new Set([
  "rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch", "color",
]);
const VALID_HEX_RE = /^(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/iu;
const MASK_PROPERTY_RE = /^(?:-webkit-)?mask(?:-|$)/u;
const COLOR_PROPERTY_RE =
  /(?:^|-)color$|^(?:background(?:-image)?|border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?|outline|box-shadow|text-shadow|fill|stroke|text-decoration|text-emphasis|column-rule|(?:backdrop-)?filter)$/u;

function literalColors(value: string, colorProperty: boolean): readonly string[] {
  const ast = parsedValue(value);
  if (ast === undefined) return [];
  const found: string[] = [];
  walk(ast, {
    enter(node) {
      if (node.type === "Url" || node.type === "String" || (node.type === "Function" && keyword(node.name) === "var")) {
        return walk.skip;
      }
      if (node.type === "Hash" && VALID_HEX_RE.test(node.value)) found.push(`#${node.value}`);
      else if (colorProperty && node.type === "Identifier" && NAMED_COLORS.has(keyword(node.name))) found.push(node.name);
      else if (node.type === "Function" && COLOR_FUNCTIONS.has(keyword(node.name))) {
        let dynamic = false;
        walk(node, {
          enter(child) {
            if (child.type === "Function" && keyword(child.name) === "var") dynamic = true;
          },
        });
        if (!dynamic) found.push(`${node.name}()`);
        return walk.skip;
      }
      return undefined;
    },
  });
  return found;
}

function parsedValue(value: string): Value | undefined {
  try {
    const parsed = parse(value, { context: "value" });
    if (parsed.type !== "Value") return undefined;
    return parsed;
  } catch {
    return undefined;
  }
}

const literalColorRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, LITERAL_COLOR_NAME, { actual: enabled })) return;
  root.walkDecls((declaration) => {
    const property = keyword(declaration.prop);
    if (property.startsWith("--") || MASK_PROPERTY_RE.test(property)) return;
    for (const color of literalColors(declaration.value, COLOR_PROPERTY_RE.test(property))) {
      stylelint.utils.report({
        ruleName: LITERAL_COLOR_NAME,
        result,
        node: declaration,
        word: color,
        message: `Use a theme token (a custom property or token utility) instead of the literal color '${color}' in '${declaration.prop}'.`,
      });
    }
  });
};
literalColorRule.ruleName = LITERAL_COLOR_NAME;
literalColorRule.messages = {
  literal: "Use a theme token instead of a literal color outside custom-property definitions.",
};
literalColorRule.meta = { url: DOCS_URL };

export default [
  stylelint.createPlugin(SHORTHAND_RESET_NAME, shorthandResetRule),
  stylelint.createPlugin(UNSAFE_OUTLINE_NAME, unsafeOutlineRule),
  stylelint.createPlugin(REDUCED_MOTION_NAME, reducedMotionRule),
  stylelint.createPlugin(LITERAL_COLOR_NAME, literalColorRule),
];
