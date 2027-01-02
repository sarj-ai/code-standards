/** @fileoverview no-word-boundary-beside-non-ascii-letter — Do not put `\b` beside an Arabic or other non-ASCII letter. */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { getPropertyName, isUnshadowedGlobal, scopedStaticString } from "../utils/static-string.js";

const NAME = "no-word-boundary-beside-non-ascii-letter";

// Longer or deeper patterns are generated, and reading them could take long or exhaust the stack.
const MAX_PATTERN_LENGTH = 10_000;
const MAX_GROUP_DEPTH = 100;
const RANGE_SAMPLES = 64;

const TOKEN =
  /\\u\{[\da-f]+\}|\\u[\da-f]{4}|\\x[\da-f]{2}|\\[pk][<{][^>}]*[>}]|\\.|\[(?:\\.|[^\\\]])*\]|\((?:\?(?:<?[!=]|<[^>]*>|[ims-]*:))?|[*+?]\??|\{\d+(?:,\d*)?\}\??|[^\\]/giu;
const ESCAPE = /\\(?:u\{(?<braced>[\da-f]+)\}|u(?<unicode>[\da-f]{4})|x(?<byte>[\da-f]{2})|.)/giu;
const QUANTIFIER = /^(?:[*+?]\??|\{\d.*)$/u;
const OPTIONAL_QUANTIFIER = /^(?:[*?]|\{0+(?:,.*)?\})\??$/u;
const NAMED_ESCAPE = /\\[pk][<{][^>}]*[>}]/giu;
const NON_ASCII_LETTER = /(?=\P{ASCII})[\p{L}\p{M}\p{N}]/u;
const NON_ASCII_RANGE = /(?<first>\P{ASCII})-(?<last>\P{ASCII})/gu;
const NON_LATIN_SCRIPT = /\\p\{(?:Script|Script_Extensions|sc|scx)=(?!Latin|Latn|Common|Zyyy|Inherited|Zinh|Qaai)/u;
const EVERYTHING_BUT_ASCII = /^\[\^\\(?:0|x00|u0000)-\\(?:x7f|u007f)\]$/iu;

interface CharacterAtom {
  readonly kind: "character";
  isOptional: boolean;
  readonly isAsciiWord: boolean;
  readonly isNonAsciiLetter: boolean;
}

interface GroupAtom {
  readonly kind: "ahead" | "behind" | "group" | "refused";
  isOptional: boolean;
  readonly alternatives: Sequence[];
}

interface BoundaryAtom {
  readonly kind: "boundary";
  isOptional: boolean;
}

type Atom = CharacterAtom | GroupAtom | BoundaryAtom;
type Direction = "left" | "right";

interface Sequence {
  readonly atoms: Atom[];
  readonly group: GroupAtom;
  readonly depth: number;
  // Where the group that holds this alternative stands.
  readonly outer: { readonly sequence: Sequence; readonly index: number } | null;
}

interface Neighbours {
  readonly found: readonly CharacterAtom[];
  // True when the boundary can also touch what stands outside the sequence.
  readonly isOpen: boolean;
}

const LOOKAROUND_KINDS: Readonly<Record<string, GroupAtom["kind"]>> = {
  "(?!": "refused",
  "(?<!": "refused",
  "(?<=": "behind",
  "(?=": "ahead",
};

function hasUnusableBoundary(pattern: string): boolean {
  return sequencesOf(pattern).some((sequence) => sequence.atoms.some((atom, index) =>
    atom.kind === "boundary" && (isUnusable(sequence, index, "left") || isUnusable(sequence, index, "right"))));
}

function sequencesOf(pattern: string): readonly Sequence[] {
  // Every alternative of the pattern and of its groups.
  const sequences: Sequence[] = [];
  const startSequence = (group: GroupAtom, outer: Sequence["outer"], depth: number): Sequence => {
    const started: Sequence = { atoms: [], group, outer, depth };
    group.alternatives.push(started);
    sequences.push(started);
    return started;
  };
  let sequence = startSequence({ kind: "group", isOptional: false, alternatives: [] }, null, 0);
  for (const [token] of pattern.matchAll(TOKEN)) {
    if (token.startsWith("(")) {
      const group: GroupAtom = { kind: LOOKAROUND_KINDS[token] ?? "group", isOptional: false, alternatives: [] };
      const index = sequence.atoms.push(group) - 1;
      sequence = startSequence(group, { sequence, index }, sequence.depth + 1);
      if (sequence.depth > MAX_GROUP_DEPTH) return [];
    } else if (token === ")") {
      if (sequence.outer === null) return [];
      ({ sequence } = sequence.outer);
    } else if (token === "|") sequence = startSequence(sequence.group, sequence.outer, sequence.depth);
    else if (QUANTIFIER.test(token)) markOptional(sequence.atoms.at(-1), token);
    else sequence.atoms.push(token === String.raw`\b` ? { kind: "boundary", isOptional: false } : characterAtom(token));
  }
  return sequences;
}

function markOptional(atom: Atom | undefined, quantifier: string): void {
  if (atom !== undefined && OPTIONAL_QUANTIFIER.test(quantifier)) atom.isOptional = true;
}

function characterAtom(token: string): CharacterAtom {
  // Reads a character, an escape or a class. A negated class names what it refuses, so it counts as neither kind.
  const text = token.startsWith("[^") ? "" : token.replaceAll(ESCAPE, (escape, ...match) => {
    const { braced, unicode, byte } = match.at(-1) as Readonly<Record<string, string | undefined>>;
    const digits = braced ?? unicode ?? byte;
    if (digits === undefined) return escape;
    const point = Number.parseInt(digits, 16);
    return point <= 0x10_FF_FF ? String.fromCodePoint(point) : "";
  });
  const literal = text.replaceAll(NAMED_ESCAPE, "");
  return {
    kind: "character",
    isOptional: false,
    isAsciiWord: /\\[dw]/u.test(literal) || /\w/u.test(literal.replaceAll(/\\./gu, "")),
    isNonAsciiLetter: EVERYTHING_BUT_ASCII.test(token) || NON_LATIN_SCRIPT.test(text) || NON_ASCII_LETTER.test(literal) ||
      [...literal.matchAll(NON_ASCII_RANGE)].some((range) => holdsLetter(range.groups?.["first"] ?? "", range.groups?.["last"] ?? "")),
  };
}

function holdsLetter(first: string, last: string): boolean {
  // `[\u0590-\u05FF]` is the Hebrew block, although no letter stands at either end.
  const start = first.codePointAt(0) ?? 0;
  const step = Math.max(1, Math.floor(((last.codePointAt(0) ?? 0) - start) / RANGE_SAMPLES));
  return Array.from({ length: RANGE_SAMPLES }, (_, index) => start + index * step)
    .some((point) => point <= (last.codePointAt(0) ?? 0) && NON_ASCII_LETTER.test(String.fromCodePoint(point)));
}

function isUnusable(sequence: Sequence, index: number, side: Direction): boolean {
  // `\d\bريال` asks for the change from a digit to a letter, which `\b` does find.
  return neighbours(sequence, index, side).found.some((atom) => atom.isNonAsciiLetter) &&
    !touchesAsciiWord(sequence, index, side === "left" ? "right" : "left");
}

function touchesAsciiWord(sequence: Sequence, index: number, side: Direction): boolean {
  let place: Sequence["outer"] = { sequence, index };
  while (place !== null) {
    const { found, isOpen } = neighbours(place.sequence, place.index, side);
    if (found.some((atom) => atom.isAsciiWord)) return true;
    if (!isOpen) return false;
    place = place.sequence.outer;
  }
  return false;
}

function neighbours(sequence: Sequence, index: number, side: Direction): Neighbours {
  // The characters that can stand directly on one side of the atom at `index`.
  const step = side === "right" ? 1 : -1;
  const visible = side === "right" ? "ahead" : "behind";
  const found: CharacterAtom[] = [];
  for (let at = index + step; at >= 0 && at < sequence.atoms.length; at += step) {
    const atom = sequence.atoms[at];
    if (atom === undefined || atom.kind === "boundary") return { found, isOpen: false };
    if (atom.kind === "character") found.push(atom);
    const inner = atom.kind === "group" || atom.kind === visible
      ? atom.alternatives.map((alternative) => neighbours(alternative, side === "right" ? -1 : alternative.atoms.length, side)) : [];
    for (const alternative of inner) found.push(...alternative.found);
    const isPassable = atom.isOptional || (atom.kind === "group" ? inner.some((alternative) => alternative.isOpen) : atom.kind !== "character");
    if (!isPassable) return { found, isOpen: false };
  }
  return { found, isOpen: true };
}

function patternText(node: Node, source: SourceCode): string | null {
  if (node.type === "TaggedTemplateExpression") {
    const isRaw = node.tag.type === "MemberExpression" && node.tag.object.type === "Identifier" && node.tag.object.name === "String" &&
      getPropertyName(node.tag) === "raw";
    return isRaw && node.quasi.expressions.length === 0 ? node.quasi.quasis[0]?.value.raw ?? null : null;
  }
  return scopedStaticString(node, source);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not put `\\b` beside an Arabic or other non-ASCII letter in a regular expression.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      asciiBoundary:
        "`\\b` counts only A-Z, a-z, 0-9 and _ as letters of a word, so it finds no word edge beside an Arabic or accented letter, and such a word is missed or cut. Use `(?<![\\p{L}\\p{N}_]\\p{M}*)` before the word and `(?!\\p{M}*[\\p{L}\\p{N}_])` after it, with the `u` flag.",
    },
  },
  createOnce(context) {
    const check = (node: Node, pattern: string | null, flags: string) => {
      if (pattern !== null && pattern.length <= MAX_PATTERN_LENGTH && pattern.includes(String.raw`\b`) && !flags.includes("v") && hasUnusableBoundary(pattern)) {
        context.report({ node, messageId: "asciiBoundary" });
      }
    };
    const checkConstructor = (node: Extract<Node, { readonly type: "CallExpression" | "NewExpression" }>) => {
      const [pattern, flags] = node.arguments;
      if (
        pattern === undefined || node.callee.type !== "Identifier" || node.callee.name !== "RegExp" ||
        !isUnshadowedGlobal(context.sourceCode, node.callee)
      ) return;
      check(pattern, patternText(pattern, context.sourceCode), flags === undefined ? "" : scopedStaticString(flags, context.sourceCode) ?? "");
    };
    return {
      before() {
        const { text } = context.sourceCode;
        return text.includes(String.raw`\b`) && !isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text);
      },
      Literal(node) {
        if ("regex" in node) check(node, node.regex.pattern, node.regex.flags);
      },
      CallExpression: checkConstructor,
      NewExpression: checkConstructor,
    };
  },
});
