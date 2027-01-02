import stylelint, { type Rule } from "stylelint";
import type { AtRule, ChildNode, Declaration, Node as PostcssNode, Root, Rule as PostcssRule } from "postcss";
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

import { createFixedFontSizeRule, FIXED_FONT_SIZE_NAME } from "./stylelint-font-size.js";
import { createLayoutAnimationRule, LAYOUT_ANIMATION_NAME } from "./stylelint-layout-animation.js";
import { createFixedLineHeightRule, FIXED_LINE_HEIGHT_NAME } from "./stylelint-line-height.js";
import { createMediaQueryRangeRule, MEDIA_RANGE_NAME } from "./stylelint-media-range.js";
import {
  createUnlayeredTailwindBaseRule,
  UNLAYERED_TAILWIND_BASE_NAME,
} from "./stylelint-tailwind-base.js";

const SHORTHAND_RESET_NAME = "@sarj/no-modern-shorthand-reset";
const UNSAFE_OUTLINE_NAME = "@sarj/no-unsafe-outline-none";
const REDUCED_MOTION_NAME = "@sarj/require-reduced-motion-guard";
const LITERAL_COLOR_NAME = "@sarj/no-literal-color-outside-token";
const DEAD_VENDOR_NAME = "@sarj/no-dead-vendor-property";
const AXIS_SHORTHAND_NAME = "@sarj/prefer-axis-shorthand";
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
const NO_PREFERENCE_MOTION_RE = /prefers-reduced-motion\s*:\s*no-preference/i;
const ANY_REDUCED_MOTION_RE = /prefers-reduced-motion/i;
const INFINITE_ANIMATION_RE = /\binfinite\b/i;
const SCROLL_BEHAVIOR_RESETS: ReadonlySet<string> = new Set([
  "auto",
  "initial",
  "unset",
  "revert",
  "revert-layer",
]);
const FOCUS_STATES: ReadonlySet<string> = new Set(["focus", "focus-visible", "focus-within"]);
const INVISIBLE_MARK_RE =
  /^(?:none|transparent|0(?:px)?|0(?:px)?\s+0(?:px)?\s+(?:#0000|transparent))$/iu;
const FOCUS_MARK_RE =
  /^(?:(--tw-ring).*|(box-shadow|filter)|(background)(?:-color|-image)?|(text-decoration)(?:-line)?|(border)(?:-(?:top|right|bottom|left|block|inline))?(?:-(?:start|end))?(?:-(?:color|width|style|image))?)$/u;
/** A selector that applies only in some state, so what it draws can mark that state. */
const STATE_SELECTOR_RE =
  /:(?:focus|hover|active)|\[(?:data-(?:highlighted|focus|hover|active|selected|state)|aria-(?:selected|current|checked|pressed|expanded))/iu;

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
  readonly focused: boolean;
  /** The combinator that follows; undefined for the subject. */
  readonly combinator: string | undefined;
  /** What holds focus inside it: X for `:has(X:focus)`, anything for `:focus-within`. */
  readonly focusedInside: ReadonlySet<string> | undefined;
}
type Chain = readonly Compound[];

interface FocusMark {
  readonly chain: Chain;
  /** The properties that draw it on the focused element; empty when another element shows it. */
  readonly kinds: ReadonlySet<string>;
  readonly order: number;
}

/** The focus marks a stylesheet draws, by the element that has to be focused. */
interface FocusMarks {
  readonly outlined: Chain[];
  /** Marked without an outline, or on another element. */
  readonly marked: FocusMark[];
  /** Containers marked while something inside them has focus. */
  readonly containers: Chain[];
}

function markKind(declaration: Declaration): string | undefined {
  const match = FOCUS_MARK_RE.exec(keyword(declaration.prop));
  return match?.slice(1).find((kind) => kind !== undefined);
}

function kindsOf(declarations: readonly Declaration[], visible: boolean): ReadonlySet<string> {
  return new Set(
    declarations
      .filter((declaration) => INVISIBLE_MARK_RE.test(declaration.value.trim()) !== visible)
      .map(markKind)
      .filter((kind) => kind !== undefined),
  );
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

/** One chain per alternative the selector stands for; empty when it does not parse. */
function chainsOf(selector: string): readonly Chain[] {
  return selectorsOf(parsedSelector(selector)).flatMap((parsed) =>
    expanded([...parsed.children]).map(compoundsOf),
  );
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
  if (node?.type === "Selector") return [node];
  if (node?.type !== "SelectorList") return [];
  return [...node.children].filter((child) => child.type === "Selector");
}

/** Writes `:is(a, b)` and `:where(a, b)` out as one selector for each alternative. */
function expanded(nodes: readonly CssNode[]): readonly (readonly CssNode[])[] {
  return nodes.reduce<readonly (readonly CssNode[])[]>(
    (selectors, node) =>
      selectors.flatMap((before) => alternativesTo(node).map((after) => [...before, ...after])),
    [[]],
  );
}

function alternativesTo(node: CssNode): readonly (readonly CssNode[])[] {
  if (node.type !== "PseudoClassSelector" || !["is", "where"].includes(keyword(node.name))) {
    return [[node]];
  }
  const inner = argumentsOf(node).flatMap((selector) => expanded([...selector.children]));
  const simple = inner.every((nodes) => nodes.every((child) => child.type !== "Combinator"));
  return simple && inner.length > 0 ? inner : [[node]];
}

function argumentsOf(pseudo: PseudoClassSelector): readonly Selector[] {
  return [...(pseudo.children ?? [])].flatMap(selectorsOf);
}

function compoundsOf(nodes: readonly CssNode[]): Chain {
  const chain: Compound[] = [];
  let compound: CssNode[] = [];
  for (const node of nodes) {
    if (node.type === "Combinator") {
      chain.push(compoundOf(compound, node.name));
      compound = [];
    } else {
      compound.push(...hostParts(node));
    }
  }
  return [...chain, compoundOf(compound, undefined)];
}

/** `:host(.a:focus)` as the host and the simple selectors it has to match. */
function hostParts(node: CssNode): readonly CssNode[] {
  if (node.type !== "PseudoClassSelector" || keyword(node.name) !== "host") return [node];
  return [
    { ...node, children: null },
    ...argumentsOf(node).flatMap((selector) => [...selector.children]),
  ];
}

function compoundOf(nodes: readonly CssNode[], combinator: string | undefined): Compound {
  const simples = new Set<string>();
  let focused = false;
  let focusedInside: ReadonlySet<string> | undefined;
  for (const node of nodes) {
    if (node.type !== "PseudoClassSelector") {
      if (node.type !== "TypeSelector" || node.name !== "*") simples.add(generate(node));
      continue;
    }
    const name = keyword(node.name);
    const inside = focusedInsideOf(node);
    focusedInside ??= inside;
    if (FOCUS_STATES.has(name)) focused = true;
    else if (name === "before" || name === "after") simples.add(`::${name}`);
    else if (name !== "active" && inside === undefined) simples.add(generate(node).toLowerCase());
  }
  return { simples, focused, combinator, focusedInside };
}

function focusedInsideOf(pseudo: PseudoClassSelector): ReadonlySet<string> | undefined {
  const name = keyword(pseudo.name);
  if (name === "focus-within") return new Set();
  if (name !== "has") return undefined;
  return argumentsOf(pseudo)
    .map((part) => compoundsOf([...part.children]).at(-1))
    .find((compound) => compound?.focused)?.simples;
}

function focusMarks(root: Root): FocusMarks {
  const marks: FocusMarks = { outlined: [], marked: [], containers: [] };
  let order = 0;
  root.walkRules((block) => {
    order += 1;
    const declarations = declarationsOf(block);
    const kinds = kindsOf(declarations, true);
    if (kinds.size === 0 && !declarations.some(drawsOutline)) return;
    for (const chain of resolvedSelectors(block).flatMap(chainsOf)) {
      for (const [index, compound] of chain.entries()) {
        const upTo = chain.slice(0, index + 1);
        if (compound.focusedInside !== undefined) marks.containers.push(upTo);
        if (!compound.focused) continue;
        const generated = [...compound.simples].some(isGeneratedBox);
        const element = new Set([...compound.simples].filter((simple) => !isGeneratedBox(simple)));
        const focused = [...chain.slice(0, index), { ...compound, simples: element }];
        const elsewhere = generated || index < chain.length - 1;
        if (elsewhere) marks.marked.push({ chain: focused, kinds: new Set(), order });
        else if (kinds.size > 0) marks.marked.push({ chain: focused, kinds, order });
        else marks.outlined.push(focused);
      }
    }
  });
  return marks;
}

function isGeneratedBox(simple: string): boolean {
  return /^::(?:before|after)$/u.test(simple);
}

/** Whether every element the specific selector matches also matches the general one. */
function covers(general: Chain, specific: Chain): boolean {
  const subject = general.at(-1);
  const target = specific.at(-1);
  if (!subject || !target || !subject.simples.isSubsetOf(target.simples)) return false;
  let at = specific.length - 2;
  for (const outer of general.slice(0, -1).toReversed()) {
    if (outer.combinator === " ") {
      while (at >= 0 && !(encloses(specific[at]) && matches(outer, specific[at]))) at -= 1;
    } else if (outer.combinator !== specific[at]?.combinator || !matches(outer, specific[at])) {
      return false;
    }
    if (at < 0) return false;
    at -= 1;
  }
  return true;
}

function encloses(compound: Compound | undefined): boolean {
  return compound?.combinator === " " || compound?.combinator === ">";
}

function matches(general: Compound, specific: Compound | undefined): boolean {
  return specific !== undefined && general.simples.isSubsetOf(specific.simples);
}

function keepsFocusVisible(
  chain: Chain,
  marks: FocusMarks,
  removed: ReadonlySet<string>,
  order: number,
): boolean {
  return (
    chain.at(-1)?.simples.has(":not(:focus-visible)") === true ||
    marks.marked.some(
      (mark) =>
        covers(mark.chain, chain) &&
        (mark.kinds.size === 0 ||
          !mark.kinds.isSubsetOf(removed) ||
          // Equally specific and later, so it wins over the declaration that removes it.
          (mark.order > order && covers(chain, mark.chain))),
    ) ||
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
      (compound, index) => encloses(compound) && covers(container, chain.slice(0, index + 1)),
    )
  );
}

const unsafeOutlineRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, UNSAFE_OUTLINE_NAME, { actual: enabled })) return;
  let marks: FocusMarks | undefined;
  let order = 0;
  root.walkRules((block) => {
    order += 1;
    const declarations = declarationsOf(block);
    const suppressions = declarations.filter(isOutlineSuppression);
    if (suppressions.length === 0) return;
    marks ??= focusMarks(root);
    const known = marks;
    const marked = kindsOf(declarations, true).size > 0;
    const hidden = kindsOf(declarations, false);
    const safe = resolvedSelectors(block).every((selector) => {
      if (marked && STATE_SELECTOR_RE.test(selector)) return true;
      const chains = chainsOf(selector);
      return (
        chains.length > 0 &&
        chains.every((chain) =>
          // A base rule only resets its own look; a focus rule removes the mark.
          keepsFocusVisible(chain, known, chain.at(-1)?.focused ? hidden : new Set(), order),
        )
      );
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

function hasNoPreferenceMotionAncestor(node: PostcssNode): boolean {
  let current = node.parent;
  while (current !== undefined) {
    if (
      current.type === "atrule" &&
      keyword((current as AtRule).name) === "media" &&
      NO_PREFERENCE_MOTION_RE.test((current as AtRule).params)
    )
      return true;
    current = current.parent;
  }
  return false;
}

const reducedMotionRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, REDUCED_MOTION_NAME, { actual: enabled })) return;
  let hasGlobalGuard = false;
  let hasScrollBehaviorReset = false;
  root.walkAtRules(/^media$/i, (atRule) => {
    if (!REDUCED_MOTION_RE.test(atRule.params)) return;
    hasGlobalGuard = true;
    atRule.walkDecls(/^scroll-behavior$/i, (declaration) => {
      if (SCROLL_BEHAVIOR_RESETS.has(keyword(declaration.value.trim()))) {
        hasScrollBehaviorReset = true;
      }
    });
  });

  if (!hasGlobalGuard) {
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
  }

  if (!hasScrollBehaviorReset) {
    root.walkDecls(/^scroll-behavior$/i, (declaration) => {
      if (
        keyword(declaration.value.trim()) !== "smooth" ||
        hasNoPreferenceMotionAncestor(declaration)
      )
        return;
      stylelint.utils.report({
        ruleName: REDUCED_MOTION_NAME,
        result,
        node: declaration,
        word: declaration.value,
        message: `Smooth scrolling 'scroll-behavior: smooth' has no '@media (prefers-reduced-motion: reduce)' reset ('scroll-behavior: auto') in this stylesheet.`,
      });
    });
  }
};
reducedMotionRule.ruleName = REDUCED_MOTION_NAME;
reducedMotionRule.messages = {
  missingGuard:
    "Pair custom @keyframes, infinite animations, and scroll-behavior: smooth with a prefers-reduced-motion media query.",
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
const OPAQUE_FUNCTIONS: ReadonlySet<string> = new Set(["var", "element", "-moz-element", "paint"]);
const DYNAMIC_FUNCTIONS: ReadonlySet<string> = new Set(["var", "env", "attr", "light-dark"]);
const COLOR_ARGUMENT_RE =
  /^(?:(?:repeating-)?(?:linear|conic|radial)-gradient|light-dark|color-mix|contrast-color|drop-shadow)$/u;
const VALID_HEX_RE = /^(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/iu;
const MASK_PROPERTY_RE = /^(?:-webkit-)?mask(?:-|$)/u;
const COLOR_PROPERTY_RE =
  /(?:^|-)color$|^(?:background(?:-image)?|border-image(?:-source)?|border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?|outline|box-shadow|text-shadow|fill|stroke|text-decoration|text-emphasis|column-rule|(?:backdrop-)?filter)$/u;

interface LiteralColor {
  readonly label: string;
  readonly start: number;
  readonly end: number;
}

function literalColors(value: string, colorProperty: boolean): readonly LiteralColor[] {
  const ast = parsedValue(value);
  if (ast === undefined) return [];
  const found: LiteralColor[] = [];
  walk(ast, {
    enter(node) {
      if (node.type === "Url" || node.type === "String" || (node.type === "Function" && OPAQUE_FUNCTIONS.has(keyword(node.name)))) {
        return walk.skip;
      }
      if (!node.loc) return undefined;
      const start = node.loc.start.offset;
      const end = node.loc.end.offset;
      if (node.type === "Hash" && VALID_HEX_RE.test(node.value)) {
        found.push({ label: `#${node.value}`, start, end });
      } else if (node.type === "Identifier" && NAMED_COLORS.has(keyword(node.name))) {
        const fn = this.function;
        const name = fn?.type === "Function" ? keyword(fn.name) : "";
        if (
          (fn?.children?.first === node && ["attr", "env"].includes(name)) ||
          (!colorProperty && !COLOR_ARGUMENT_RE.test(name) && !COLOR_FUNCTIONS.has(name))
        ) return undefined;
        found.push({ label: node.name, start, end });
      } else if (node.type === "Function" && COLOR_FUNCTIONS.has(keyword(node.name))) {
        let dynamic = false;
        walk(node, {
          enter(child) {
            if (
              (child.type === "Function" && DYNAMIC_FUNCTIONS.has(keyword(child.name))) ||
              // Relative colors depend on their origin, which may be a system color.
              (child.type === "Identifier" && keyword(child.name) === "from")
            ) dynamic = true;
          },
        });
        // A dynamic function can still have a literal origin or light-dark() branches.
        if (dynamic) return undefined;
        found.push({ label: `${node.name}()`, start, end });
        return walk.skip;
      }
      return undefined;
    },
  });
  return found;
}

function parsedValue(value: string): Value | undefined {
  try {
    const parsed = parse(value, { context: "value", positions: true });
    if (parsed.type !== "Value") return undefined;
    return parsed;
  } catch {
    return undefined;
  }
}

interface ColorOptions {
  readonly tokens?: Readonly<Record<string, string>>;
}

function tokenName(value: string | undefined): boolean {
  return typeof value === "string" && /^--[\w-]+$/u.test(value);
}

function tokenMap(value: unknown): boolean {
  return value instanceof Object && !Array.isArray(value) && Object.values(value).every(tokenName);
}

const literalColorRule: Rule<true, ColorOptions | undefined> = (enabled, options) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, LITERAL_COLOR_NAME,
    { actual: enabled },
    { actual: options, possible: { tokens: [tokenMap] }, optional: true },
  )) return;
  const tokens = new Map(Object.entries(options?.tokens ?? {}));
  root.walkDecls((declaration) => {
    const property = keyword(declaration.prop);
    if (property.startsWith("--") || MASK_PROPERTY_RE.test(property)) return;
    const parent = declaration.parent;
    if (parent?.type === "atrule" && keyword(parent.name) === "property") return;
    const raw = declaration.raws.value;
    let value = raw?.value === declaration.value ? raw.raw : declaration.value;
    const offset = declaration.prop.length + (declaration.raws.between ?? ":").length;
    // Work backwards so a replacement cannot shift another literal's source range.
    for (const { label, start, end } of literalColors(value, COLOR_PROPERTY_RE.test(property)).toReversed()) {
      const token = tokens.get(value.slice(start, end));
      // A hash can touch a dimension (1px#fff), but var() would join its unit.
      const canFix = tokenName(token) && (start === 0 || /[\s,(]/u.test(value.charAt(start - 1)));
      stylelint.utils.report({
        ruleName: LITERAL_COLOR_NAME,
        result,
        node: declaration,
        index: offset + start,
        endIndex: offset + end,
        message: `Use a theme token (a custom property or token utility) instead of the literal color '${label}' in '${declaration.prop}'.`,
        ...(canFix && {
          fix: () => {
            value = value.slice(0, start) + `var(${token})` + value.slice(end);
            declaration.value = value;
          },
        }),
      });
    }
  });
};
literalColorRule.ruleName = LITERAL_COLOR_NAME;
literalColorRule.messages = {
  literal: "Use a theme token instead of a literal color outside custom-property definitions.",
};
literalColorRule.meta = { url: DOCS_URL, fixable: true };

/** Internet Explorer, EdgeHTML, Presto and KHTML are gone; Safari has ignored the scrolling property since iOS 13. */
const DEAD_VENDOR_PROPERTY_RE = /^-(?:(?:ms|o|khtml)-|webkit-overflow-scrolling$)/u;

const deadVendorRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, DEAD_VENDOR_NAME, { actual: enabled })) return;
  root.walkDecls((declaration) => {
    if (!DEAD_VENDOR_PROPERTY_RE.test(keyword(declaration.prop))) return;
    stylelint.utils.report({
      ruleName: DEAD_VENDOR_NAME,
      result,
      node: declaration,
      word: declaration.prop,
      message: `No supported browser reads '${declaration.prop}'. Delete it; if a browser still needs the effect, use the standard property.`,
      // An emptied block can still be a CSS Modules export or a Tailwind utility that other code names.
      ...(declaration.parent?.nodes.length !== 1 && { fix: () => void declaration.remove() }),
    });
  });
};
deadVendorRule.ruleName = DEAD_VENDOR_NAME;
deadVendorRule.messages = { dead: "No supported browser reads this vendor property." };
deadVendorRule.meta = { url: DOCS_URL, fixable: true };

/** Two properties of one block that a single shorthand replaces while lines run horizontally. */
interface SidePair {
  readonly first: string;
  readonly second: string;
  readonly shorthand: string;
  /** Other declarations of the same sides; between the two, they make the order matter. */
  readonly overlap: RegExp;
  /** Upstream proposes the four-sided shorthand when a block also sets both of these. */
  readonly rest: readonly string[];
  readonly merge: (first: readonly string[], second: readonly string[]) => string | undefined;
}

const WIDE_KEYWORDS: ReadonlySet<string> = new Set([...UNKNOWN, "initial", "unset"]);
const SUBSTITUTION_RE = /(?:^|[^\w-])(?:var|attr|if|--[\w-]+)\(/iu;
const VERTICAL_MODE_RE = /^(?:vertical|sideways)-/iu;
/** These take descriptors or a fixed set of properties, or resolve logical names on their own. */
const NON_STYLE_AT_RULE_RE = /(?:^|-)(?:keyframes|page|position-try|font-face)$/u;

/** Each top and bottom pair comes before its box: merging it can complete a block and inline pair. */
const SIDE_PAIRS: readonly SidePair[] = [
  endPair("margin", "margin-"),
  axisPair("margin", /^margin(?:-|$)/u),
  endPair("padding", "padding-"),
  axisPair("padding", /^padding(?:-|$)/u),
  endPair("inset", ""),
  axisPair("inset", /^(?:inset(?:-|$)|(?:top|right|bottom|left)$)/u),
  {
    first: "border-top",
    second: "border-bottom",
    shorthand: "border-block",
    overlap: /^border/u,
    rest: ["border-left", "border-right"],
    merge: (top, bottom) => (top.join(" ") === bottom.join(" ") ? top.join(" ") : undefined),
  },
];

function endPair(box: string, side: string): SidePair {
  return {
    first: `${side}top`,
    second: `${side}bottom`,
    shorthand: `${box}-block`,
    overlap: new RegExp(`^${box}(?:-block|$)`, "u"),
    rest: [`${side}left`, `${side}right`],
    merge: ([top, ...more], [bottom, ...others]) => {
      if (top === undefined || bottom === undefined || more.length + others.length > 0) return undefined;
      return top === bottom ? top : `${top} ${bottom}`;
    },
  };
}

function axisPair(box: string, overlap: RegExp): SidePair {
  return {
    first: `${box}-block`,
    second: `${box}-inline`,
    shorthand: box,
    overlap,
    rest: [],
    merge: (block, inline) => {
      const [top, bottom = top] = block;
      const [start, end = start] = inline;
      // Different inline sides swap in right-to-left text, and one var() can stand for two values.
      if (
        top === undefined || start === undefined || start !== end ||
        [...block, ...inline].some((part) => SUBSTITUTION_RE.test(part))
      ) return undefined;
      if (top !== bottom) return `${top} ${start} ${bottom}`;
      return top === start ? top : `${top} ${start}`;
    },
  };
}

function inNonStyleAtRule(node: PostcssNode): boolean {
  let parent = node.parent as PostcssNode | undefined;
  while (parent !== undefined) {
    if (parent.type === "atrule" && NON_STYLE_AT_RULE_RE.test(keyword((parent as AtRule).name))) return true;
    parent = parent.parent;
  }
  return false;
}

interface SideMerge {
  readonly earlier: Declaration;
  readonly later: Declaration;
  readonly value: string;
  /** A missing custom property would now unset both sides instead of one. */
  readonly safe: boolean;
}

function sideMerge(nodes: readonly ChildNode[], pair: SidePair): SideMerge | undefined {
  const declarations = nodes.filter((node) => node.type === "decl");
  const named = (name: string) => declarations.filter(({ prop }) => keyword(prop) === name);
  const [first, ...repeats] = named(pair.first);
  const [second, ...others] = named(pair.second);
  if (
    first === undefined || second === undefined ||
    repeats.length + others.length + named(pair.shorthand).length > 0 ||
    Boolean(first.important) !== Boolean(second.important) ||
    (pair.rest.length > 0 && pair.rest.every((name) => named(name).length > 0))
  ) return undefined;
  const firstParts = valueParts(first);
  const secondParts = valueParts(second);
  const value = firstParts.length === 0 || secondParts.length === 0 ? undefined : pair.merge(firstParts, secondParts);
  const ends = [nodes.indexOf(first), nodes.indexOf(second)];
  const between = nodes.slice(Math.min(...ends) + 1, Math.max(...ends));
  const independent = between.every(
    (node) => node.type === "comment" || (node.type === "decl" && !pair.overlap.test(keyword(node.prop))),
  );
  if (value === undefined || !independent) return undefined;
  const [earlier, later] = nodes.indexOf(first) < nodes.indexOf(second) ? [first, second] : [second, first];
  return { earlier, later, value, safe: first.value === second.value || !SUBSTITUTION_RE.test(value) };
}

// The space-separated parts of a value; empty when a shorthand cannot repeat them.
function valueParts({ raws, value }: Declaration): readonly string[] {
  const nodes = raws.value === undefined ? [...(parsedValue(value)?.children ?? [])] : [];
  const fixed = nodes.every(
    (node) => node.type !== "Operator" && !(node.type === "Identifier" && WIDE_KEYWORDS.has(keyword(node.name))),
  );
  return fixed ? nodes.flatMap(({ loc }) => (loc ? [value.slice(loc.start.offset, loc.end.offset)] : [])) : [];
}

const axisShorthandRule: Rule = (enabled) => (root, result) => {
  if (!stylelint.utils.validateOptions(result, AXIS_SHORTHAND_NAME, { actual: enabled })) return;
  const blocks = new Set<NonNullable<Declaration["parent"]>>();
  let vertical = false;
  root.walkDecls((declaration) => {
    vertical ||= keyword(declaration.prop).endsWith("writing-mode") && VERTICAL_MODE_RE.test(declaration.value.trim());
    if (declaration.parent !== undefined && !inNonStyleAtRule(declaration)) blocks.add(declaration.parent);
  });
  // The block axis is then no longer top to bottom for some elements.
  if (vertical) return;
  for (const block of blocks) {
    for (const pair of SIDE_PAIRS) {
      const merge = sideMerge(block.nodes, pair);
      if (merge === undefined) continue;
      const { earlier, later, value, safe } = merge;
      stylelint.utils.report({
        ruleName: AXIS_SHORTHAND_NAME,
        result,
        node: later,
        word: later.prop,
        message: `Write '${pair.shorthand}: ${value}' instead of '${pair.first}' and '${pair.second}'.`,
        ...(safe && {
          fix: () => {
            earlier.remove();
            later.prop = pair.shorthand;
            later.value = value;
          },
        }),
      });
    }
  }
};
axisShorthandRule.ruleName = AXIS_SHORTHAND_NAME;
axisShorthandRule.messages = { pair: "One shorthand replaces these two declarations." };
axisShorthandRule.meta = { url: DOCS_URL, fixable: true };

const fixedFontSizeRule = createFixedFontSizeRule(DOCS_URL);
const fixedLineHeightRule = createFixedLineHeightRule(DOCS_URL);
const layoutAnimationRule = createLayoutAnimationRule(DOCS_URL);
const mediaQueryRangeRule = createMediaQueryRangeRule(DOCS_URL);
const unlayeredTailwindBaseRule = createUnlayeredTailwindBaseRule(DOCS_URL);

export default [
  stylelint.createPlugin(SHORTHAND_RESET_NAME, shorthandResetRule),
  stylelint.createPlugin(UNSAFE_OUTLINE_NAME, unsafeOutlineRule),
  stylelint.createPlugin(REDUCED_MOTION_NAME, reducedMotionRule),
  stylelint.createPlugin(LITERAL_COLOR_NAME, literalColorRule),
  stylelint.createPlugin(DEAD_VENDOR_NAME, deadVendorRule),
  stylelint.createPlugin(FIXED_FONT_SIZE_NAME, fixedFontSizeRule),
  stylelint.createPlugin(FIXED_LINE_HEIGHT_NAME, fixedLineHeightRule),
  stylelint.createPlugin(LAYOUT_ANIMATION_NAME, layoutAnimationRule),
  stylelint.createPlugin(AXIS_SHORTHAND_NAME, axisShorthandRule),
  stylelint.createPlugin(MEDIA_RANGE_NAME, mediaQueryRangeRule),
  stylelint.createPlugin(UNLAYERED_TAILWIND_BASE_NAME, unlayeredTailwindBaseRule),
];
