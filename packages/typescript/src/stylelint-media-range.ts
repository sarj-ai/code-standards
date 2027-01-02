import stylelint, { type Rule } from "stylelint";
import type { AtRule } from "postcss";

export const MEDIA_RANGE_NAME = "@sarj/prefer-media-query-range";

const RANGE_FEATURES: ReadonlySet<string> = new Set([
  "width",
  "height",
  "aspect-ratio",
  "color",
  "color-index",
  "monochrome",
  "resolution",
]);

const LEGACY_BOUND_RE = /^(?<prefix>min|max)-(?<feature>[a-z-]+)\s*:\s*(?<value>.+)$/iu;
const FEATURE_MENTION_RE = /\b(?:(?:min|max)-)?(width|height|aspect-ratio|color|color-index|monochrome|resolution)\b/giu;
const DISALLOWED_VALUE_RE = /[:<>=,;]|(?:\b(?:and|or|not|theme)\b\s*\(?)|--[\w-]/iu;
const WORD_CHAR_RE = /[^\s(),]/u;

interface MediaBound {
  readonly feature: string;
  readonly bound: "low" | "high";
  readonly inclusive: boolean;
  readonly value: string;
}

interface ParenItem {
  readonly kind: "paren";
  readonly text: string;
  readonly inner: string;
  readonly start: number;
  readonly end: number;
}

interface WordItem {
  readonly kind: "word";
  readonly lower: string;
  readonly start: number;
  readonly end: number;
}

type BranchItem = ParenItem | WordItem;

interface ConjunctionEntry {
  readonly paren: ParenItem;
  readonly andBefore: WordItem | null;
}

interface CollapsibleRange {
  readonly earlier: ParenItem;
  readonly later: ParenItem;
  readonly andBeforeLater: WordItem;
  readonly replacement: string;
  readonly original: string;
}

interface TextEdit {
  readonly start: number;
  readonly end: number;
  readonly text: string;
}

export function createMediaQueryRangeRule(docsUrl: string): Rule {
  const rule: Rule = (enabled) => (root, result) => {
    if (!stylelint.utils.validateOptions(result, MEDIA_RANGE_NAME, { actual: enabled })) return;
    root.walkAtRules(/^media$/iu, (atRule: AtRule) => {
      const { params } = atRule;
      const rawParams = atRule.raws.params?.raw ?? params;
      if (rawParams.includes("/*")) return;
      const branches = splitTopLevelCommas(params);
      if (branches === null) return;

      const ranges = branches.flatMap(({ start, end }) => collapsibleRangesInBranch(params, start, end));
      if (ranges.length === 0) return;

      const rewritten = applyTextEdits(params, ranges);
      const offset = 1 + atRule.name.length + (atRule.raws.afterName ?? " ").length;
      for (const range of ranges) {
        stylelint.utils.report({
          ruleName: MEDIA_RANGE_NAME,
          result,
          node: atRule,
          index: offset + range.earlier.start,
          endIndex: offset + range.later.end,
          message: `Write '${range.replacement}' instead of '${range.original}'.`,
          fix: () => {
            atRule.params = rewritten;
          },
        });
      }
    });
  };
  rule.ruleName = MEDIA_RANGE_NAME;
  rule.messages = { range: "Combine lower and upper media feature bounds into one range." };
  rule.meta = { url: docsUrl, fixable: true };
  return rule;
}

function splitTopLevelCommas(params: string): readonly { readonly start: number; readonly end: number }[] | null {
  const branches: { readonly start: number; readonly end: number }[] = [];
  let start = 0;
  const ok = walkTopLevel(params, (ch, index) => {
    if (ch !== ",") return true;
    branches.push({ start, end: index });
    start = index + 1;
    return true;
  });
  if (!ok) return null;
  branches.push({ start, end: params.length });
  return branches;
}

function collapsibleRangesInBranch(params: string, branchStart: number, branchEnd: number): readonly CollapsibleRange[] {
  const items = tokenizeBranch(params, branchStart, branchEnd);
  if (items === null) return [];
  const entries = parseConjunctionParens(items);
  if (entries === null) return [];

  const { mentionCounts, boundsByFeature } = indexFeatureBounds(entries);
  const ranges: CollapsibleRange[] = [];
  for (const [feature, list] of boundsByFeature) {
    if (mentionCounts.get(feature) !== 2) continue;
    const range = buildCollapsibleRange(feature, list);
    if (range !== null) ranges.push(range);
  }
  return ranges;
}

function indexFeatureBounds(entries: readonly ConjunctionEntry[]): {
  readonly mentionCounts: ReadonlyMap<string, number>;
  readonly boundsByFeature: ReadonlyMap<string, readonly { readonly entry: ConjunctionEntry; readonly bound: MediaBound }[]>;
} {
  const mentionCounts = new Map<string, number>();
  const boundsByFeature = new Map<string, { readonly entry: ConjunctionEntry; readonly bound: MediaBound }[]>();
  for (const entry of entries) {
    for (const feature of mentionedFeatures(entry.paren.inner)) {
      mentionCounts.set(feature, (mentionCounts.get(feature) ?? 0) + 1);
    }
    const parsed = parseSingleBound(entry.paren.inner);
    if (parsed === null) continue;
    const list = boundsByFeature.get(parsed.feature) ?? [];
    list.push({ entry, bound: parsed });
    boundsByFeature.set(parsed.feature, list);
  }
  return { mentionCounts, boundsByFeature };
}

function buildCollapsibleRange(
  feature: string,
  list: readonly { readonly entry: ConjunctionEntry; readonly bound: MediaBound }[],
): CollapsibleRange | null {
  const [first, second, extra] = list;
  if (
    first === undefined ||
    second === undefined ||
    extra !== undefined ||
    first.bound.bound === second.bound.bound ||
    second.entry.andBefore === null
  ) {
    return null;
  }
  const low = first.bound.bound === "low" ? first.bound : second.bound;
  const high = first.bound.bound === "high" ? first.bound : second.bound;
  const lowArrow = low.inclusive ? "<=" : "<";
  const highArrow = high.inclusive ? "<=" : "<";
  return {
    earlier: first.entry.paren,
    later: second.entry.paren,
    andBeforeLater: second.entry.andBefore,
    replacement: `(${low.value} ${lowArrow} ${feature} ${highArrow} ${high.value})`,
    original: `${first.entry.paren.text} and ${second.entry.paren.text}`,
  };
}

function tokenizeBranch(params: string, branchStart: number, branchEnd: number): readonly BranchItem[] | null {
  const items: BranchItem[] = [];
  let index = branchStart;

  while (index < branchEnd) {
    const ch = params.charAt(index);
    if (/\s/u.test(ch)) {
      index += 1;
      continue;
    }
    if (ch === "(") {
      const close = findMatchingParen(params, index, branchEnd);
      if (close === -1) return null;
      items.push({
        kind: "paren",
        text: params.slice(index, close + 1),
        inner: params.slice(index + 1, close),
        start: index,
        end: close + 1,
      });
      index = close + 1;
      continue;
    }
    if (!WORD_CHAR_RE.test(ch)) return null;
    const start = index;
    while (index < branchEnd && WORD_CHAR_RE.test(params.charAt(index))) index += 1;
    items.push({ kind: "word", lower: params.slice(start, index).toLowerCase(), start, end: index });
  }
  return items;
}

function findMatchingParen(text: string, openIndex: number, limit: number): number {
  let depth = 0;
  for (let index = openIndex; index < limit; index += 1) {
    const ch = text.charAt(index);
    if (ch === '"' || ch === "'") {
      index = findStringEnd(text, index, limit);
      if (index === -1) return -1;
      continue;
    }
    if (ch === "(") depth += 1;
    else if (ch === ")") {
      depth -= 1;
      if (depth === 0) return index;
    }
  }
  return -1;
}

function parseConjunctionParens(items: readonly BranchItem[]): readonly ConjunctionEntry[] | null {
  if (items.length < 3 || items.some((item) => item.kind === "word" && item.lower === "or")) {
    return null;
  }
  let cursor = skipMediaTypePrefix(items);
  if (cursor === -1) return null;

  const entries: ConjunctionEntry[] = [];
  let andBefore: WordItem | null = null;
  while (cursor < items.length) {
    const current = items[cursor];
    if (current?.kind !== "paren") return null;
    entries.push({ paren: current, andBefore });
    cursor += 1;
    if (cursor === items.length) break;
    const next = items[cursor];
    if (next?.kind !== "word" || next.lower !== "and" || cursor + 1 >= items.length) return null;
    andBefore = next;
    cursor += 1;
  }
  return entries.length >= 2 ? entries : null;
}

function skipMediaTypePrefix(items: readonly BranchItem[]): number {
  const first = items[0];
  if (first?.kind !== "word") return 0;
  if (first.lower === "and") return -1;

  let afterType = 1;
  if (first.lower === "not" || first.lower === "only") {
    const mediaType = items[1];
    if (
      mediaType?.kind !== "word" ||
      mediaType.lower === "and" ||
      mediaType.lower === "not" ||
      mediaType.lower === "only"
    ) {
      return -1;
    }
    afterType = 2;
  }
  const connector = items[afterType];
  return connector?.kind === "word" && connector.lower === "and" ? afterType + 1 : -1;
}

function mentionedFeatures(inner: string): readonly string[] {
  const features = new Set<string>();
  for (const match of inner.matchAll(FEATURE_MENTION_RE)) {
    const name = match[1]?.toLowerCase();
    if (name !== undefined) features.add(name);
  }
  return [...features];
}

function parseSingleBound(inner: string): MediaBound | null {
  const trimmed = inner.trim();
  if (trimmed.length === 0) return null;

  const legacy = LEGACY_BOUND_RE.exec(trimmed);
  if (legacy?.groups !== undefined) {
    const { prefix: rawPrefix, feature: rawFeature, value: rawValue } = legacy.groups;
    const prefix = rawPrefix?.toLowerCase();
    const feature = rawFeature?.toLowerCase();
    const value = rawValue?.trim() ?? "";
    if (feature === undefined || !RANGE_FEATURES.has(feature) || !isCleanValue(value)) return null;
    return { feature, bound: prefix === "min" ? "low" : "high", inclusive: true, value };
  }

  const cmp = findSingleComparator(trimmed);
  if (cmp === null) return null;
  const left = trimmed.slice(0, cmp.start).trim();
  const right = trimmed.slice(cmp.end).trim();
  const leftLower = left.toLowerCase();
  const rightLower = right.toLowerCase();
  const inclusive = cmp.op.endsWith("=");

  if (RANGE_FEATURES.has(leftLower) && isCleanValue(right)) {
    return { feature: leftLower, bound: cmp.op.startsWith(">") ? "low" : "high", inclusive, value: right };
  }
  if (RANGE_FEATURES.has(rightLower) && isCleanValue(left)) {
    return { feature: rightLower, bound: cmp.op.startsWith("<") ? "low" : "high", inclusive, value: left };
  }
  return null;
}

function isCleanValue(value: string): boolean {
  return value.length > 0 && !DISALLOWED_VALUE_RE.test(value) && hasBalancedParens(value);
}

function hasBalancedParens(value: string): boolean {
  return walkTopLevel(value, () => true);
}

function findSingleComparator(
  inner: string,
): { readonly op: string; readonly start: number; readonly end: number } | null {
  let found: { readonly op: string; readonly start: number; readonly end: number } | null = null;
  const ok = walkTopLevel(inner, (ch, index) => {
    if ((found !== null && index < found.end) || (ch !== "<" && ch !== ">" && ch !== "=")) {
      return true;
    }
    if (ch === "=" || found !== null) return false;
    const width = inner.charAt(index + 1) === "=" ? 2 : 1;
    found = { op: inner.slice(index, index + width), start: index, end: index + width };
    return true;
  });
  return ok ? found : null;
}

function applyTextEdits(params: string, ranges: readonly CollapsibleRange[]): string {
  const edits: TextEdit[] = [];
  for (const range of ranges) {
    edits.push({ start: range.earlier.start, end: range.earlier.end, text: range.replacement });
    let removeStart = range.andBeforeLater.start;
    while (removeStart > 0 && /\s/u.test(params.charAt(removeStart - 1))) removeStart -= 1;
    edits.push({ start: removeStart, end: range.later.end, text: "" });
  }
  edits.sort((left, right) => right.start - left.start);
  let output = params;
  for (const edit of edits) {
    output = output.slice(0, edit.start) + edit.text + output.slice(edit.end);
  }
  return output;
}

function walkTopLevel(text: string, onTopChar: (ch: string, index: number) => boolean): boolean {
  let depth = 0;
  for (let index = 0; index < text.length; index += 1) {
    const ch = text.charAt(index);
    if (ch === '"' || ch === "'") {
      index = findStringEnd(text, index, text.length);
      if (index === -1) return false;
      continue;
    }
    if (ch === "(") {
      depth += 1;
    } else if (ch === ")") {
      depth -= 1;
      if (depth < 0) return false;
    } else if (depth === 0 && !onTopChar(ch, index)) {
      return false;
    }
  }
  return depth === 0;
}

function findStringEnd(text: string, openQuoteIndex: number, limit: number): number {
  const quote = text.charAt(openQuoteIndex);
  for (let index = openQuoteIndex + 1; index < limit; index += 1) {
    const ch = text.charAt(index);
    if (ch === "\\") index += 1;
    else if (ch === quote) return index;
  }
  return -1;
}
