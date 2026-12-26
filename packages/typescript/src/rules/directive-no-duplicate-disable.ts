/**
 * @fileoverview directive-no-duplicate-disable — no disable directive for a rule that is already disabled.
 *
 * Port of `@eslint-community/eslint-comments/no-duplicate-disable` 4.8.1 that
 * also reads `oxlint-*` directives (see `../utils/directive-comments.ts`).
 */

import type { Comment, Fixer, FixFn } from "@oxlint/plugins";

import { defineRule, type SourceCode } from "../types.js";
import { commentLineEndings, ownLineCommentRemovalRange, trailingCommentRemovalRange } from "../utils/comment-edits.js";
import {
  directiveAreas,
  lte,
  ruleIdLocation,
  type DisabledArea,
  type DuplicateDisable,
} from "../utils/directive-comments.js";
import { docsUrl } from "../utils/docs-url.js";

const NAME = "directive-no-duplicate-disable";
const PREFIX_RE = /^\s*(eslint|oxlint)-/u;
const KEYWORD_RE = /^(\s*)(\S+)/u;
const RULE_DELIMITER_RE = /[\s,]+/u;
const RULE_WORD_RE = /[^\s,]+/gu;
const LIST_TAIL_RE = /^\s*(?:-{2,}[\s\S]*)?$/u;
const RULE_ID_RE = /^@?\w[\w@/-]*$/u;
const REASON_RE = /\s-{2,}\s([\s\S]*)$/u;
const UNSAFE_LINE_SEP_RE = /\r(?!\n)|[\u2028\u2029]/u;
const PRECEDING_OXLINT_NEXT_LINE_RE = /\boxlint-disable-next-line\b/iu;

type DirectivePrefix = "eslint" | "oxlint";
type DisableDirective = ReturnType<SourceCode["getDisableDirectives"]>["directives"][number];

export default defineRule({
  meta: {
    type: "problem",
    fixable: "code",
    docs: {
      description: "Disallow `eslint-disable` and `oxlint-disable` directives for rules that are already disabled there.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      duplicate: "All rules have been disabled already.",
      duplicateRule: "'{{ruleId}}' rule has been disabled already.",
    },
  },
  createOnce(context) {
    return {
      Program(): void {
        const { sourceCode } = context;
        const { areas, duplicateDisables } = directiveAreas(sourceCode);
        if (duplicateDisables.length === 0) return;

        const { directives } = sourceCode.getDisableDirectives();
        const directiveByComment = new Map<Comment, DisableDirective>(
          directives.map((directive) => [directive.node, directive]),
        );
        const enables = directives.filter((directive) => directive.type === "enable");
        const fixesByComment = computeCommentFixes(sourceCode, areas, duplicateDisables, directiveByComment, enables);
        const fixedComments = new Set<Comment>();

        for (const { comment, ruleId } of duplicateDisables) {
          const fix = fixedComments.has(comment) ? null : (fixesByComment.get(comment) ?? null);
          if (fix !== null) fixedComments.add(comment);
          context.report({
            loc: ruleIdLocation(sourceCode, comment, ruleId),
            ...(ruleId === null ? { messageId: "duplicate" } : { messageId: "duplicateRule", data: { ruleId } }),
            ...(fix !== null && { fix }),
          });
        }
      },
    };
  },
});

function computeCommentFixes(
  sourceCode: SourceCode,
  areas: readonly DisabledArea[],
  duplicateDisables: readonly DuplicateDisable[],
  directiveByComment: ReadonlyMap<Comment, DisableDirective>,
  enables: readonly DisableDirective[],
): Map<Comment, FixFn> {
  const byComment = new Map<Comment, DuplicateDisable[]>();
  for (const duplicate of duplicateDisables) {
    const group = byComment.get(duplicate.comment);
    if (group === undefined) byComment.set(duplicate.comment, [duplicate]);
    else group.push(duplicate);
  }

  const fixes = new Map<Comment, FixFn>();
  const removedAreaIndices = new Set<number>();
  const removedComments = new Set<Comment>();

  for (const [comment, group] of byComment) {
    const directive = directiveByComment.get(comment);
    if (directive === undefined) continue;

    const removableRuleIndices = new Set<number>();
    const removableAreas: number[] = [];
    for (const duplicate of group) {
      if (!isSafelyCovered(duplicate, areas, enables, removedAreaIndices)) continue;
      removableRuleIndices.add(duplicate.ruleIndex);
      removableAreas.push(duplicate.areaIndex);
    }
    if (removableRuleIndices.size === 0) continue;

    const keptReasons = new Set(
      [...directiveByComment.keys()]
        .filter((other) => other.range[0] < comment.range[0] && !removedComments.has(other))
        .map(directiveReason),
    );
    const fix = buildCommentFix(sourceCode, comment, directive, removableRuleIndices, keptReasons);
    if (fix === null) continue;

    fixes.set(comment, fix);
    if (removesWholeComment(directive, removableRuleIndices)) removedComments.add(comment);
    for (const areaIndex of removableAreas) removedAreaIndices.add(areaIndex);
  }

  return fixes;
}

function isSafelyCovered(
  duplicate: DuplicateDisable,
  areas: readonly DisabledArea[],
  enables: readonly DisableDirective[],
  removedAreaIndices: ReadonlySet<number>,
): boolean {
  const dupPrefix = directivePrefix(duplicate.comment);
  if (dupPrefix === null) return false;
  const { area, areaIndex } = duplicate;

  for (let index = areaIndex - 1; index >= 0; index -= 1) {
    const candidate = removedAreaIndices.has(index) ? undefined : areas[index];
    if (candidate !== undefined && areaCovers(candidate, area, dupPrefix, enables)) return true;
  }
  return false;
}

function areaCovers(
  covering: DisabledArea,
  duplicate: DisabledArea,
  duplicatePrefix: DirectivePrefix,
  enables: readonly DisableDirective[],
): boolean {
  if (
    (covering.ruleId !== null && covering.ruleId !== duplicate.ruleId) ||
    !lte(covering.start, duplicate.start) ||
    (covering.end !== null && !lte(duplicate.start, covering.end)) ||
    !prefixCovers(directivePrefix(covering.comment), duplicatePrefix) ||
    // Span containment: covering must last at least as long as duplicate.
    (covering.end !== null && (duplicate.end === null || !lte(duplicate.end, covering.end))) ||
    // Removing a closed block disable must not leave its matching `enable` orphaned.
    (duplicate.kind === "block" && duplicate.closedBy !== null && (covering.kind !== "block" || covering.closedBy !== duplicate.closedBy))
  ) {
    return false;
  }
  // A rule-specific `enable` between a blanket block disable and this duplicate pokes a hole.
  return !(
    covering.ruleId === null &&
    duplicate.ruleId !== null &&
    covering.kind === "block" &&
    hasInterveningRuleEnable(enables, covering, duplicate, duplicate.ruleId)
  );
}

function hasInterveningRuleEnable(
  enables: readonly DisableDirective[],
  covering: DisabledArea,
  duplicate: DisabledArea,
  ruleId: string,
): boolean {
  const limit = duplicate.end ?? duplicate.start;
  for (const directive of enables) {
    const position = directive.node.loc.start;
    if (directive.node === duplicate.closedBy || !lte(covering.start, position) || !lte(position, limit)) continue;
    if (directive.value === "" || directive.value.split(RULE_DELIMITER_RE).includes(ruleId)) return true;
  }
  return false;
}

function directivePrefix(comment: Comment): DirectivePrefix | null {
  const prefix = PREFIX_RE.exec(comment.value)?.[1];
  return prefix === "eslint" || prefix === "oxlint" ? prefix : null;
}

function prefixCovers(covering: DirectivePrefix | null, duplicate: DirectivePrefix): boolean {
  if (covering === null) return false;
  return covering === duplicate || (covering === "eslint" && duplicate === "oxlint");
}

function buildCommentFix(
  sourceCode: SourceCode,
  comment: Comment,
  directive: DisableDirective,
  removableRuleIndices: ReadonlySet<number>,
  keptReasons: ReadonlySet<string>,
): FixFn | null {
  const ruleIds = directive.value === "" ? null : directive.value.split(RULE_DELIMITER_RE);
  // `no-console - prints` has no valid reason, and without its rule it would disable every rule.
  if (ruleIds?.some((ruleId) => ruleId !== "" && !RULE_ID_RE.test(ruleId)) === true) return null;
  if (removesWholeComment(directive, removableRuleIndices)) {
    const reason = directiveReason(comment);
    return reason === "" || keptReasons.has(reason) ? fullCommentRemovalFix(sourceCode, comment) : null;
  }
  return ruleIds === null ? null : subsetRuleRemovalFix(comment, directive, ruleIds, removableRuleIndices);
}

function removesWholeComment(directive: DisableDirective, removableRuleIndices: ReadonlySet<number>): boolean {
  return directive.value === ""
    ? removableRuleIndices.has(0)
    : directive.value.split(RULE_DELIMITER_RE).every((_, index) => removableRuleIndices.has(index));
}

/** What a directive says after `--`, with its whitespace collapsed. */
function directiveReason(comment: Comment): string {
  return (REASON_RE.exec(comment.value)?.[1] ?? "").replaceAll(/\s+/gu, " ").trim();
}

function fullCommentRemovalFix(sourceCode: SourceCode, comment: Comment): FixFn | null {
  const text = sourceCode.text;
  const lineStart = text.lastIndexOf("\n", Math.max(0, comment.range[0] - 1)) + 1;
  const beforeOnLine = text.slice(lineStart, comment.range[0]);
  if (/^[\t ]*$/u.test(beforeOnLine)) {
    const precedingLineStart = text.lastIndexOf("\n", Math.max(0, lineStart - 2)) + 1;
    const removal = PRECEDING_OXLINT_NEXT_LINE_RE.test(text.slice(precedingLineStart, lineStart))
      ? null
      : ownLineCommentRemovalRange(text, comment);
    const endings = removal === null ? null : commentLineEndings(text, removal);
    if (removal === null || endings === null) return null;
    // Trim the preserved trailing line ending so adjacent own-line fixes never touch at a boundary.
    let end = removal.range[1];
    let replacementEnd = endings.length;
    while (end > removal.range[0] && replacementEnd > 0 && text[end - 1] === endings[replacementEnd - 1]) {
      end -= 1;
      replacementEnd -= 1;
    }
    const replacement = endings.slice(0, replacementEnd);
    return (fixer: Fixer) => fixer.replaceTextRange([removal.range[0], end], replacement);
  }
  const before = sourceCode.getTokenBefore(comment, { includeComments: true });
  const removal = before === null || before.loc.end.line !== comment.loc.start.line
    ? null
    : trailingCommentRemovalRange(text, comment);
  if (removal === null || commentLineEndings(text, removal) !== "") return null;
  return (fixer: Fixer) => fixer.removeRange([removal.range[0], removal.range[1]]);
}

interface RuleToken {
  readonly word: string;
  readonly start: number;
  readonly end: number;
}

function subsetRuleRemovalFix(
  comment: Comment,
  directive: DisableDirective,
  ruleIds: readonly string[],
  removableRuleIndices: ReadonlySet<number>,
): FixFn | null {
  const keywordMatch = KEYWORD_RE.exec(comment.value);
  if (keywordMatch === null) return null;
  const afterKeyword = keywordMatch[0].length;
  const rest = comment.value.slice(afterKeyword);
  const leadingWs = rest.length - rest.trimStart().length;
  const listText = directive.value;
  if (
    leadingWs === 0 ||
    listText.length === 0 ||
    !rest.startsWith(listText, leadingWs) ||
    !LIST_TAIL_RE.test(rest.slice(leadingWs + listText.length)) ||
    UNSAFE_LINE_SEP_RE.test(listText)
  ) {
    return null;
  }

  const tokens = parseRuleListTokens(listText, ruleIds);
  if (tokens === null) return null;

  const keptIndices = tokens.map((_, index) => index).filter((index) => !removableRuleIndices.has(index));
  const replacement = renderKeptRuleList(listText, tokens, keptIndices);
  if (replacement === null) return null;

  const listStart = comment.range[0] + 2 + afterKeyword + leadingWs;
  const listEnd = listStart + listText.length;
  return (fixer: Fixer) => fixer.replaceTextRange([listStart, listEnd], replacement);
}

function parseRuleListTokens(listText: string, ruleIds: readonly string[]): readonly RuleToken[] | null {
  const tokens: RuleToken[] = [...listText.matchAll(RULE_WORD_RE)].map((match) => ({
    word: match[0],
    start: match.index,
    end: match.index + match[0].length,
  }));
  const first = tokens[0];
  const last = tokens.at(-1);
  if (
    tokens.length !== ruleIds.length ||
    tokens.length < 2 ||
    first === undefined ||
    last === undefined ||
    first.start !== 0 ||
    last.end !== listText.length ||
    !tokens.every((token, index) => token.word === ruleIds[index])
  ) {
    return null;
  }
  return tokens;
}

function renderKeptRuleList(
  listText: string,
  tokens: readonly RuleToken[],
  keptIndices: readonly number[],
): string | null {
  if (keptIndices.length === 0 || keptIndices.length === tokens.length) return null;
  const parts: string[] = [];
  for (const [position, tokenIndex] of keptIndices.entries()) {
    const token = tokens[tokenIndex];
    if (token === undefined) return null;
    if (position > 0) {
      const previousToken = tokens[tokenIndex - 1];
      if (previousToken === undefined) return null;
      parts.push(listText.slice(previousToken.end, token.start));
    }
    parts.push(token.word);
  }
  return parts.join("");
}
