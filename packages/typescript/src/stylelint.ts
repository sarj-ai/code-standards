import stylelint, { type Rule } from "stylelint";
import type { AtRule, Declaration, Node as PostcssNode, Root, Rule as PostcssRule } from "postcss";
import {
  generate,
  ident,
  parse,
  walk,
  type CssNode,
  type PseudoClassSelector,
  type Selector,
  type SelectorList,
  type Value,
} from "@eslint/css-tree";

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

const ZERO_LENGTH_RE = /^0+(?:\.0+)?(?:[a-z%]+)?$/i;
const REDUCED_MOTION_RE = /prefers-reduced-motion\s*:\s*reduce/i;
const ANY_REDUCED_MOTION_RE = /prefers-reduced-motion/i;
const INFINITE_ANIMATION_RE = /\binfinite\b/i;
const FOCUS_STATES: ReadonlySet<string> = new Set(["focus", "focus-visible", "focus-within"]);
const INTERACTION_STATES: ReadonlySet<string> = new Set([
  ...FOCUS_STATES,
  "active",
  "hover",
]);
const INVISIBLE_MARK_RE =
  /^(?:none|transparent|0(?:px)?|0(?:px)?\s+0(?:px)?\s+(?:#0000|transparent))$/iu;
const FOCUS_MARK_RE =
  /^(?:--.+|box-shadow|background(?:-color|-image)?|text-decoration(?:-line)?|border(?:-(?:top|right|bottom|left|block|inline))?(?:-(?:start|end))?(?:-(?:color|width|style))?)$/u;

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

/** One compound selector with its focus and `:active` states taken out. */
interface Compound {
  readonly simples: ReadonlySet<string>;
  readonly states: ReadonlySet<string>;
  /** Whether a descendant or child combinator follows, so the subject sits inside it. */
  readonly encloses: boolean;
  /** What holds focus inside it: X for `:has(X:focus)`, anything for `:focus-within`. */
  readonly focusedInside: ReadonlySet<string> | undefined;
}
type Chain = readonly Compound[];

/** The focus marks a stylesheet draws, by the element that has to be focused. */
interface FocusMarks {
  readonly outlined: Chain[];
  /** Marked without an outline, or through a descendant, so `outline: none` cannot undo it. */
  readonly marked: Chain[];
  /** Containers marked while something inside them has focus. */
  readonly containers: Chain[];
}

function drawsFocusMark(declaration: Declaration): boolean {
  const value = declaration.value.trim();
  return FOCUS_MARK_RE.test(keyword(declaration.prop)) && !INVISIBLE_MARK_RE.test(value);
}

function drawsOutline(declaration: Declaration): boolean {
  return (
    ["outline", "outline-style", "outline-width"].includes(keyword(declaration.prop)) &&
    !isOutlineSuppression(declaration) &&
    !/\btransparent\b/iu.test(declaration.value)
  );
}

function declarationsOf(block: PostcssRule): readonly Declaration[] {
  return block.nodes.filter((node) => node.type === "decl");
}

/** The selectors of a rule, with native nesting written out. */
function resolvedSelectors(block: PostcssRule): readonly string[] {
  let parent: PostcssNode | undefined = block.parent;
  while (parent !== undefined && parent.type !== "rule") parent = parent.parent;
  if (parent === undefined) return block.selectors;
  return resolvedSelectors(parent as PostcssRule).flatMap((outer) =>
    block.selectors.map((inner) =>
      inner.includes("&") ? inner.replaceAll("&", outer) : `${outer} ${inner}`,
    ),
  );
}

/** The compounds of one selector; empty when it does not parse. */
function chainOf(selector: string): Chain {
  return selectorsOf(parsedSelector(selector)).flatMap(compoundsOf);
}

function parsedSelector(selector: string): SelectorList | undefined {
  try {
    const parsed = parse(selector, { context: "selectorList" });
    if (parsed.type !== "SelectorList") return undefined;
    return parsed;
  } catch {
    return undefined;
  }
}

function selectorsOf(node: CssNode | undefined): readonly Selector[] {
  if (node?.type !== "SelectorList") return [];
  return [...node.children].filter((child) => child.type === "Selector");
}

function compoundsOf(selector: Selector): Chain {
  const chain: Compound[] = [];
  let nodes: CssNode[] = [];
  for (const node of selector.children) {
    if (node.type === "Combinator") {
      chain.push(compoundOf(nodes, node.name === " " || node.name === ">"));
      nodes = [];
    } else {
      nodes.push(node);
    }
  }
  return [...chain, compoundOf(nodes, false)];
}

function compoundOf(nodes: readonly CssNode[], encloses: boolean): Compound {
  const simples = new Set<string>();
  const states = new Set<string>();
  let focusedInside: ReadonlySet<string> | undefined;
  for (const node of nodes) {
    const found = node.type === "PseudoClassSelector" ? statesOf(node) : [];
    const inside = node.type === "PseudoClassSelector" ? focusedInsideOf(node) : undefined;
    for (const state of found) states.add(state);
    focusedInside ??= inside;
    const universal = node.type === "TypeSelector" && node.name === "*";
    const onlyWhileActive = found.length > 0 && !found.includes("hover");
    if (!universal && !onlyWhileActive && inside === undefined) simples.add(generate(node));
  }
  return { simples, states, encloses, focusedInside };
}

/** The states a pseudo-class stands for: its own, or those of `:is(:focus, :active)`. */
function statesOf(pseudo: PseudoClassSelector): readonly string[] {
  const name = keyword(pseudo.name);
  if (INTERACTION_STATES.has(name)) return [name];
  if (name !== "is" && name !== "where") return [];
  const alternatives = alternativesOf(pseudo).map(onlyState);
  const states = alternatives.filter((state) => state !== undefined);
  return states.length === alternatives.length ? states : [];
}

function focusedInsideOf(pseudo: PseudoClassSelector): ReadonlySet<string> | undefined {
  const name = keyword(pseudo.name);
  if (name === "focus-within") return new Set();
  if (name !== "has") return undefined;
  return alternativesOf(pseudo)
    .map((part) => compoundsOf(part).at(-1))
    .find(holdsFocus)?.simples;
}

function alternativesOf(pseudo: PseudoClassSelector): readonly Selector[] {
  return [...(pseudo.children ?? [])].flatMap(selectorsOf);
}

function onlyState(selector: Selector): string | undefined {
  const [first, ...rest] = selector.children;
  if (first?.type !== "PseudoClassSelector" || rest.length > 0) return undefined;
  const state = keyword(first.name);
  return INTERACTION_STATES.has(state) ? state : undefined;
}

function holdsFocus(compound: Compound | undefined): boolean {
  return compound !== undefined && [...compound.states].some((state) => FOCUS_STATES.has(state));
}

function focusMarks(root: Root): FocusMarks {
  const marks: FocusMarks = { outlined: [], marked: [], containers: [] };
  root.walkRules((block) => {
    const declarations = declarationsOf(block);
    const marked = declarations.some(drawsFocusMark);
    if (!marked && !declarations.some(drawsOutline)) return;
    for (const chain of resolvedSelectors(block).map(chainOf)) {
      for (const [index, compound] of chain.entries()) {
        const upTo = chain.slice(0, index + 1);
        if (compound.focusedInside !== undefined) marks.containers.push(upTo);
        if (!holdsFocus(compound)) continue;
        const elsewhere = index < chain.length - 1 || [...compound.simples].some(isPseudoElement);
        const element = new Set([...compound.simples].filter((simple) => !isPseudoElement(simple)));
        (marked || elsewhere ? marks.marked : marks.outlined).push([
          ...chain.slice(0, index),
          { ...compound, simples: element },
        ]);
      }
    }
  });
  return marks;
}

function isPseudoElement(simple: string): boolean {
  return simple.startsWith("::");
}

/** Whether every element the specific selector matches also matches the general one. */
function covers(general: Chain, specific: Chain): boolean {
  const subject = general.at(-1);
  const target = specific.at(-1);
  if (!subject || !target || !subject.simples.isSubsetOf(target.simples)) return false;
  let at = specific.length - 2;
  for (const outer of general.slice(0, -1).toReversed()) {
    while (at >= 0 && !specific[at]?.simples.isSupersetOf(outer.simples)) at -= 1;
    if (at < 0) return false;
    at -= 1;
  }
  return true;
}

function keepsFocusVisible(chain: Chain, marks: FocusMarks): boolean {
  return (
    chain.at(-1)?.simples.has(":not(:focus-visible)") === true ||
    marks.marked.some((mark) => covers(mark, chain)) ||
    marks.outlined.some((mark) => covers(mark, chain) && covers(chain, mark)) ||
    marks.containers.some((container) => marksFocusInside(container, chain))
  );
}

function marksFocusInside(container: Chain, chain: Chain): boolean {
  const focused = container.at(-1)?.focusedInside;
  const target = chain.at(-1);
  if (!focused || !target || !focused.isSubsetOf(target.simples)) return false;
  // `.card:has(.link:focus)` names the link, so `.link` alone is known to sit in a card.
  const named = [...focused].some((simple) => /^[.#[]/u.test(simple));
  return (
    named ||
    chain.some(
      (compound, index) => compound.encloses && covers(container, chain.slice(0, index + 1)),
    )
  );
}

const unsafeOutlineRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, UNSAFE_OUTLINE_NAME, { actual: enabled })) return;
  let marks: FocusMarks | undefined;
  root.walkRules((block) => {
    const declarations = declarationsOf(block);
    const suppressions = declarations.filter(isOutlineSuppression);
    if (suppressions.length === 0) return;
    marks ??= focusMarks(root);
    const known = marks;
    const marked = declarations.some(drawsFocusMark);
    const safe = resolvedSelectors(block).every((selector) => {
      const chain = chainOf(selector);
      const interacting = (chain.at(-1)?.states.size ?? 0) > 0;
      return (marked && interacting) || keepsFocusVisible(chain, known);
    });
    if (safe) return;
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
