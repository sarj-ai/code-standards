/**
 * @fileoverview no-missing-money-as-zero — branch on a missing monetary value instead of coalescing it to zero.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsFile, type TsrsType, type TsrsTypeFlags, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-missing-money-as-zero";
const MAX_SOURCE_LENGTH = 200_000;
const WORD_RE = /[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+/gu;

const MONEY_TOKENS: ReadonlySet<string> = new Set([
  "cost",
  "costs",
  "price",
  "prices",
  "amount",
  "amounts",
  "balance",
  "balances",
  "fee",
  "fees",
  "cents",
  "cent",
  "revenue",
  "spend",
  "spending",
  "budget",
  "subtotal",
  "tax",
  "taxes",
  "vat",
  "discount",
  "discounts",
  "credit",
  "credits",
  "usd",
  "sar",
  "eur",
  "gbp",
  "payout",
  "invoice",
  "salary",
  "wage",
  "surcharge",
  "commission",
  "refund",
]);

const AGGREGATE_CHILD_TOKENS: ReadonlySet<string> = new Set([
  "total",
  "value",
  "net",
  "gross",
  "sum",
  "min",
  "max",
  "delta",
  "used",
  "remaining",
]);

const NON_MONEY_TOKENS: ReadonlySet<string> = new Set([
  "count",
  "counts",
  "index",
  "idx",
  "len",
  "length",
  "size",
  "retry",
  "retries",
  "attempt",
  "attempts",
  "token",
  "tokens",
  "char",
  "chars",
  "byte",
  "bytes",
  "ms",
  "sec",
  "second",
  "seconds",
  "minute",
  "minutes",
  "hour",
  "hours",
  "day",
  "days",
  "percent",
  "pct",
  "ratio",
  "rate",
  "weight",
  "score",
  "point",
  "points",
  "star",
  "stars",
  "rank",
  "level",
  "step",
  "page",
  "offset",
  "width",
  "height",
  "opacity",
  "delay",
  "timeout",
  "duration",
  "id",
  "ids",
  "num",
  "number",
  "scroll",
  "blur",
  "zoom",
  "indent",
  "shift",
  "padding",
  "border",
  "pixel",
  "pixels",
  "px",
  "rem",
  "em",
  "deg",
  "rad",
  "alpha",
  "scale",
  "rotate",
  "translate",
]);

const ARRAY_CONSUMER_METHODS: ReadonlySet<string> = new Set([
  "reduce",
  "reduceRight",
  "map",
  "flatMap",
  "forEach",
  "every",
  "some",
  "find",
  "findIndex",
  "filter",
]);

const MUTATING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "push",
  "unshift",
  "splice",
  "fill",
  "copyWithin",
]);

type CallbackFunction = ESTree.ArrowFunctionExpression | ESTree.Function;
type BinaryNode = Extract<Node, { type: "BinaryExpression" }>;

interface NullishExclusion {
  readonly excludesNull: boolean;
  readonly excludesUndefined: boolean;
}

interface Candidate {
  readonly reportNode: Node;
  readonly exprNode: Node;
  readonly exclusion: NullishExclusion;
}

const NO_EXCLUSION: NullishExclusion = { excludesNull: false, excludesUndefined: false };
const EXCLUDES_NULL: NullishExclusion = { excludesNull: true, excludesUndefined: false };
const EXCLUDES_UNDEFINED: NullishExclusion = { excludesNull: false, excludesUndefined: true };
const EXCLUDES_BOTH: NullishExclusion = { excludesNull: true, excludesUndefined: true };

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Branch on a missing monetary value instead of coalescing it to zero.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noMissingMoneyAsZero:
        "`{{expr}}` may be missing or unreported; coalescing it to `0` turns an unknown monetary value into a measured zero. Handle the missing case explicitly before computing with it.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];

    function recordCandidate(reportNode: Node, exprNode: Node): void {
      const segments = extractAccessSegments(exprNode);
      if (segments.length === 0 || !isMonetaryAccess(segments)) return;
      const exclusion = filterNullishExclusion(reportNode, exprNode, context.sourceCode);
      if (exclusion.excludesNull && exclusion.excludesUndefined) return;
      candidates.push({ reportNode, exprNode, exclusion });
    }

    return {
      before() {
        candidates = [];
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          isTestFile(file) ||
          isGeneratedFile(file, source.text) ||
          !source.text.includes("0") ||
          (!source.text.includes("??") && !source.text.includes("||") && !source.text.includes("?"))
        ) {
          return false;
        }
        return true;
      },
      LogicalExpression(node: ESTree.LogicalExpression) {
        if ((node.operator !== "??" && node.operator !== "||") || !isZeroLiteral(node.right)) return;
        recordCandidate(node, node.left);
      },
      AssignmentExpression(node: ESTree.AssignmentExpression) {
        if ((node.operator !== "??=" && node.operator !== "||=") || !isZeroLiteral(node.right)) return;
        recordCandidate(node, node.left);
      },
      ConditionalExpression(node: ESTree.ConditionalExpression) {
        const consequentZero = isZeroLiteral(node.consequent);
        const alternateZero = isZeroLiteral(node.alternate);
        if (consequentZero === alternateZero) return;
        const valueBranch = consequentZero ? node.alternate : node.consequent;
        const testedExpr = extractNullishZeroTernaryTarget(node.test, consequentZero);
        if (testedExpr === null) return;
        const testedSegments = strictAccessSegments(testedExpr);
        const branchSegments = strictAccessSegments(valueBranch);
        if (testedSegments.length === 0 || !segmentsEqual(testedSegments, branchSegments)) return;
        recordCandidate(node, testedExpr);
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const items = candidates;
        candidates = [];
        const tsrs = tsrsServices(context);
        let allowed: boolean[] | null = null;
        if (tsrs !== null) {
          allowed = tsrs.run((file) => {
            const programOptions = file.program.getCompilerOptions();
            const strictNullChecks = Boolean(
              programOptions.strictNullChecks ??
                programOptions.strict ??
                tsrs.compilerOptions.strictNullChecks ??
                tsrs.compilerOptions.strict ??
                false,
            );
            return evaluateCandidates(file, items, strictNullChecks);
          });
        }
        for (const [index, candidate] of items.entries()) {
          if (allowed !== null && allowed[index] !== true) continue;
          context.report({
            node: candidate.reportNode,
            messageId: "noMissingMoneyAsZero",
            data: { expr: context.sourceCode.getText(candidate.exprNode) },
          });
        }
      },
    };
  },
});

function isZeroLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type !== "Literal") return false;
  if (expr.value === 0 || expr.value === 0n) return true;
  const bigintText = (expr as { readonly bigint?: string }).bigint;
  if (bigintText === undefined) return false;
  try {
    return BigInt(bigintText.replaceAll("_", "")) === 0n;
  } catch {
    return false;
  }
}

function extractNullishZeroTernaryTarget(test: Node, zeroWhenTrue: boolean): Node | null {
  const expr = unwrapExpression(test);
  if (expr.type === "LogicalExpression") return extractLogicalNullishTarget(expr, zeroWhenTrue);
  if (expr.type === "BinaryExpression") return extractBinaryNullishTarget(expr, zeroWhenTrue);
  if (zeroWhenTrue) {
    if (expr.type !== "UnaryExpression" || expr.operator !== "!") return null;
    const target = unwrapExpression(expr.argument);
    return strictAccessSegments(target).length > 0 ? target : null;
  }
  return strictAccessSegments(expr).length > 0 ? expr : null;
}

function extractLogicalNullishTarget(expr: ESTree.LogicalExpression, zeroWhenTrue: boolean): Node | null {
  if (expr.operator !== (zeroWhenTrue ? "||" : "&&")) return null;
  const left = extractNullishZeroTernaryTarget(expr.left, zeroWhenTrue);
  if (left === null) return null;
  const right = extractNullishZeroTernaryTarget(expr.right, zeroWhenTrue);
  if (right === null) return null;
  const leftSegments = strictAccessSegments(left);
  return leftSegments.length > 0 && segmentsEqual(leftSegments, strictAccessSegments(right)) ? left : null;
}

function extractBinaryNullishTarget(expr: BinaryNode, zeroWhenTrue: boolean): Node | null {
  const isNullishComparison = zeroWhenTrue
    ? expr.operator === "==" || expr.operator === "==="
    : expr.operator === "!=" || expr.operator === "!==";
  if (isNullishComparison) {
    if (isNullishOperand(expr.right)) return expr.left;
    if (isNullishOperand(expr.left)) return expr.right;
    return null;
  }
  const isTypeofComparison = zeroWhenTrue
    ? expr.operator === "!==" || expr.operator === "!="
    : expr.operator === "===" || expr.operator === "==";
  return isTypeofComparison ? extractTypeofNumericTarget(expr) : null;
}

function extractAccessSegments(node: Node): string[] {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type === "Identifier") return [expr.name];
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    if (prop === null) return [];
    const parent = extractAccessSegments(expr.object);
    return [...parent, prop];
  }
  return [];
}

function isMonetaryAccess(segments: readonly string[]): boolean {
  const terminal = segments.at(-1);
  if (terminal === undefined) return false;
  const terminalWords = splitWords(terminal);
  if (terminalWords.length === 0 || terminalWords.some((word) => NON_MONEY_TOKENS.has(word))) return false;
  if (terminalWords.some((word) => MONEY_TOKENS.has(word))) return true;

  // Allow `usage?.cost?.total ?? 0` where a monetary parent owns an aggregate child (`total`, `value`, `net`, ...).
  if (terminalWords.every((word) => AGGREGATE_CHILD_TOKENS.has(word)) && segments.length >= 2) {
    for (let index = segments.length - 2; index >= 0; index -= 1) {
      const parentSegment = segments[index];
      if (parentSegment === undefined) continue;
      const parentWords = splitWords(parentSegment);
      if (parentWords.some((word) => NON_MONEY_TOKENS.has(word))) return false;
      if (parentWords.some((word) => MONEY_TOKENS.has(word))) return true;
    }
  }
  return false;
}

function splitWords(name: string): string[] {
  const matches = name.match(WORD_RE);
  return matches === null ? [] : matches.map((word) => word.toLowerCase());
}

function filterNullishExclusion(reportNode: Node, exprNode: Node, sourceCode: SourceCode): NullishExclusion {
  const segments = strictAccessSegments(exprNode);
  const rootIdent = rootIdentifier(exprNode);
  if (rootIdent === null || segments.length < 2) return NO_EXCLUSION;

  const arrayReceiver = findEnclosingArrayReceiver(reportNode, rootIdent, sourceCode);
  if (arrayReceiver === null) return NO_EXCLUSION;

  const predicates = collectFilterPredicates(arrayReceiver, sourceCode);
  let exclusion = NO_EXCLUSION;
  for (const predicate of predicates) {
    const firstParam = predicate.params[0];
    if (firstParam?.type !== "Identifier") continue;
    const bodyExpr = extractPredicateExpression(predicate);
    if (bodyExpr === null) continue;
    const targetSegments = [firstParam.name, ...segments.slice(1)];
    exclusion = mergeExclusions(exclusion, predicateNullishExclusion(bodyExpr, targetSegments, sourceCode));
    if (exclusion.excludesNull && exclusion.excludesUndefined) return exclusion;
  }
  return exclusion;
}

function findEnclosingArrayReceiver(reportNode: Node, rootIdent: Identifier, sourceCode: SourceCode): Node | null {
  const variable = findVariable(sourceCode.getScope(rootIdent), rootIdent.name);
  if (variable === null || variable.defs.length !== 1) return null;
  const paramDef = variable.defs[0];
  if (paramDef === undefined || paramDef.type !== "Parameter") return null;

  let current = parentOf(reportNode);
  while (current !== null) {
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      const receiver = arrayReceiverForCallback(current, paramDef.name);
      if (receiver !== null) return receiver;
    }
    current = parentOf(current);
  }
  return null;
}

function arrayReceiverForCallback(callback: CallbackFunction, targetParam: Identifier): Node | null {
  const wrappedCallback = outerExpression(callback);
  const parent = parentOf(wrappedCallback);
  if (parent?.type !== "CallExpression" || parent.arguments[0] !== wrappedCallback) return null;

  const callee = unwrapExpression(parent.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  if (method === null || !ARRAY_CONSUMER_METHODS.has(method)) return null;

  const elementIndex = method === "reduce" || method === "reduceRight" ? 1 : 0;
  const elementParam = callback.params[elementIndex];
  if (elementParam?.type !== "Identifier" || elementParam !== targetParam) return null;
  return callee.object;
}

function collectFilterPredicates(receiver: Node, sourceCode: SourceCode): readonly CallbackFunction[] {
  const predicates: CallbackFunction[] = [];
  const visitedVars = new Set<TsVariable>();
  let current: Node | null = unwrapExpression(receiver);

  while (current !== null) {
    if (current.type === "ChainExpression") {
      current = unwrapExpression(current.expression);
      continue;
    }
    if (current.type === "CallExpression") {
      const next = stepFilterCall(current, predicates);
      if (next === null) break;
      current = unwrapExpression(next);
      continue;
    }
    if (current.type !== "Identifier") break;
    const init = resolveImmutableArrayInit(current, sourceCode, visitedVars);
    if (init === null) break;
    current = unwrapExpression(init);
  }

  return predicates;
}

function stepFilterCall(call: ESTree.CallExpression, predicates: CallbackFunction[]): Node | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "filter") return null;
  const firstArg = call.arguments[0];
  if (firstArg !== undefined && firstArg.type !== "SpreadElement") {
    const predicate = unwrapExpression(firstArg);
    if (predicate.type === "ArrowFunctionExpression" || predicate.type === "FunctionExpression") {
      predicates.push(predicate);
    }
  }
  return callee.object;
}

function resolveImmutableArrayInit(
  ident: Identifier,
  sourceCode: SourceCode,
  visitedVars: Set<TsVariable>,
): Node | null {
  const variable = findVariable(sourceCode.getScope(ident), ident.name);
  if (variable === null || visitedVars.has(variable)) return null;
  visitedVars.add(variable);

  const [def, extraDef] = variable.defs;
  if (def === undefined || extraDef !== undefined || def.type !== "Variable") return null;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (
    declarator.id.type !== "Identifier" ||
    declarator.init === null ||
    variable.references.some((reference) => reference.isWrite() && reference.init !== true) ||
    hasArrayMutation(variable)
  ) {
    return null;
  }
  return declarator.init;
}

function hasArrayMutation(variable: TsVariable): boolean {
  for (const reference of variable.references) {
    const ident = outerExpression(reference.identifier);
    const parent = parentOf(ident);
    if (parent?.type !== "MemberExpression" || parent.object !== ident) continue;

    const property = getPropertyName(parent);
    if (property !== null && MUTATING_ARRAY_METHODS.has(property)) return true;

    const memberOuter = outerExpression(parent);
    const grandParent = parentOf(memberOuter);
    if (
      (grandParent?.type === "AssignmentExpression" && grandParent.left === memberOuter) ||
      (grandParent?.type === "UpdateExpression" && grandParent.argument === memberOuter) ||
      (grandParent?.type === "UnaryExpression" && grandParent.operator === "delete" && grandParent.argument === memberOuter)
    ) {
      return true;
    }
  }
  return false;
}

function extractPredicateExpression(predicate: CallbackFunction): Node | null {
  if (predicate.body === null) return null;
  if (predicate.body.type !== "BlockStatement") return predicate.body;
  const [onlyStatement, extra] = predicate.body.body;
  if (onlyStatement === undefined || extra !== undefined) return null;
  return onlyStatement.type === "ReturnStatement" && onlyStatement.argument !== null ? onlyStatement.argument : null;
}

function predicateNullishExclusion(
  node: Node,
  targetSegments: readonly string[],
  sourceCode: SourceCode,
): NullishExclusion {
  const expr = unwrapExpression(node);
  if (expr.type === "LogicalExpression") {
    if (expr.operator !== "&&") return NO_EXCLUSION;
    return mergeExclusions(
      predicateNullishExclusion(expr.left, targetSegments, sourceCode),
      predicateNullishExclusion(expr.right, targetSegments, sourceCode),
    );
  }
  if (expr.type === "BinaryExpression") {
    return binaryNullishExclusion(expr, targetSegments);
  }
  if (expr.type === "CallExpression") {
    return isNumberIsFiniteCheck(expr, targetSegments, sourceCode) ? EXCLUDES_BOTH : NO_EXCLUSION;
  }
  return NO_EXCLUSION;
}

function binaryNullishExclusion(expr: BinaryNode, targetSegments: readonly string[]): NullishExclusion {
  if (expr.operator === "!=") {
    const target = otherSideOf(expr, isNullishOperand);
    return target !== null && segmentsEqual(strictAccessSegments(target), targetSegments)
      ? EXCLUDES_BOTH
      : NO_EXCLUSION;
  }
  if (expr.operator === "!==") {
    const nullTarget = otherSideOf(expr, isNullLiteral);
    if (nullTarget !== null && segmentsEqual(strictAccessSegments(nullTarget), targetSegments)) return EXCLUDES_NULL;
    const undefTarget = otherSideOf(expr, isUndefinedExpr);
    if (undefTarget !== null && segmentsEqual(strictAccessSegments(undefTarget), targetSegments)) {
      return EXCLUDES_UNDEFINED;
    }
    return NO_EXCLUSION;
  }
  if (expr.operator === "===" || expr.operator === "==") {
    const typeofTarget = extractTypeofNumericTarget(expr);
    return typeofTarget !== null && segmentsEqual(strictAccessSegments(typeofTarget), targetSegments)
      ? EXCLUDES_BOTH
      : NO_EXCLUSION;
  }
  return NO_EXCLUSION;
}

function isNumberIsFiniteCheck(
  call: ESTree.CallExpression,
  targetSegments: readonly string[],
  sourceCode: SourceCode,
): boolean {
  const [arg, extra] = call.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "isFinite") return false;
  const object = unwrapExpression(callee.object);
  if (object.type !== "Identifier" || object.name !== "Number") return false;
  const binding = findVariable(sourceCode.getScope(object), "Number");
  if (binding !== null && binding.defs.length > 0) return false;
  return segmentsEqual(strictAccessSegments(arg), targetSegments);
}

function mergeExclusions(left: NullishExclusion, right: NullishExclusion): NullishExclusion {
  return {
    excludesNull: left.excludesNull || right.excludesNull,
    excludesUndefined: left.excludesUndefined || right.excludesUndefined,
  };
}

function evaluateCandidates(
  file: TsrsFile,
  items: readonly Candidate[],
  strictNullChecks: boolean,
): boolean[] {
  const types = file.typesOf(items.map((item) => item.exprNode));
  const unions = [...new Set(types.flatMap((type) => (type?.isUnionType() === true ? [type] : [])))];
  const unionMembersList = file.batch(unions.map((union) => union.getTypes.gen()));
  const membersOf = new Map(unions.map((union, index) => [union, unionMembersList[index] ?? []]));
  const views = types.map((type) => (type === undefined ? undefined : (membersOf.get(type) ?? [type])));

  const intersections = [
    ...new Set(views.flat().flatMap((type) => (type?.isIntersectionType() === true ? [type] : []))),
  ];
  const intersectionPartsList = file.batch(intersections.map((intersection) => intersection.getTypes.gen()));
  const partsOf = new Map(
    intersections.map((intersection, index) => [intersection, intersectionPartsList[index] ?? []]),
  );

  return items.map((candidate, index) => {
    const view = views[index];
    if (view === undefined) return true;
    return shouldReportTypedCandidate(view, candidate.exclusion, partsOf, file.flags, strictNullChecks);
  });
}

function shouldReportTypedCandidate(
  members: readonly TsrsType[],
  exclusion: NullishExclusion,
  partsOf: ReadonlyMap<TsrsType, readonly TsrsType[]>,
  flags: TsrsTypeFlags,
  strictNullChecks: boolean,
): boolean {
  const summary = summarizeTypeMembers(members, partsOf, flags);
  if (summary.hasAnyOrUnknown) return true;
  const numericEligible =
    summary.hasNumeric || (!summary.hasOtherNonNullish && (summary.hasNull || summary.hasUndefined));
  if (!numericEligible) return false;
  if (!strictNullChecks) return true;
  return (summary.hasNull && !exclusion.excludesNull) || (summary.hasUndefined && !exclusion.excludesUndefined);
}

interface MemberTypeSummary {
  readonly hasAnyOrUnknown: boolean;
  readonly hasNull: boolean;
  readonly hasUndefined: boolean;
  readonly hasNumeric: boolean;
  readonly hasOtherNonNullish: boolean;
}

function summarizeTypeMembers(
  members: readonly TsrsType[],
  partsOf: ReadonlyMap<TsrsType, readonly TsrsType[]>,
  flags: TsrsTypeFlags,
): MemberTypeSummary {
  let hasAnyOrUnknown = false;
  let hasNull = false;
  let hasUndefined = false;
  let hasNumeric = false;
  let hasOtherNonNullish = false;

  for (const member of members) {
    if ((member.flags & (flags.Any | flags.Unknown)) !== 0) {
      hasAnyOrUnknown = true;
    } else if ((member.flags & flags.Null) !== 0) {
      hasNull = true;
    } else if ((member.flags & (flags.Undefined | flags.Void)) !== 0) {
      hasUndefined = true;
    } else if ((member.flags & flags.Never) !== 0) {
      continue;
    } else if (isNumericMember(member, partsOf, flags)) {
      hasNumeric = true;
    } else {
      hasOtherNonNullish = true;
    }
  }
  return { hasAnyOrUnknown, hasNull, hasUndefined, hasNumeric, hasOtherNonNullish };
}

function isNumericMember(
  member: TsrsType,
  partsOf: ReadonlyMap<TsrsType, readonly TsrsType[]>,
  flags: TsrsTypeFlags,
): boolean {
  const parts = partsOf.get(member) ?? [member];
  return parts.some((part) => (part.flags & (flags.NumberLike | flags.BigIntLike)) !== 0);
}

function otherSideOf(expr: BinaryNode, predicate: (node: Node) => boolean): Node | null {
  if (predicate(expr.right)) return expr.left;
  if (predicate(expr.left)) return expr.right;
  return null;
}

function extractTypeofNumericTarget(expr: BinaryNode): Node | null {
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  if (left.type === "UnaryExpression" && left.operator === "typeof" && isNumericTypeofLiteral(right)) {
    return left.argument;
  }
  if (right.type === "UnaryExpression" && right.operator === "typeof" && isNumericTypeofLiteral(left)) {
    return right.argument;
  }
  return null;
}

function isNumericTypeofLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "Literal" && (expr.value === "number" || expr.value === "bigint");
}

function isNullishOperand(node: Node): boolean {
  return isNullLiteral(node) || isUndefinedExpr(node);
}

function isNullLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type !== "Literal" || expr.value !== null) return false;
  const special = expr as { readonly bigint?: string; readonly regex?: unknown };
  return special.bigint === undefined && special.regex === undefined;
}

function isUndefinedExpr(node: Node): boolean {
  const expr = unwrapExpression(node);
  return (
    (expr.type === "Identifier" && expr.name === "undefined") ||
    (expr.type === "UnaryExpression" && expr.operator === "void")
  );
}

function strictAccessSegments(node: Node): string[] {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type === "Identifier") return [expr.name];
  if (expr.type === "ThisExpression") return ["this"];
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    if (prop === null) return [];
    const parent = strictAccessSegments(expr.object);
    return parent.length === 0 ? [] : [...parent, prop];
  }
  return [];
}

function rootIdentifier(node: Node): Identifier | null {
  let expr = unwrapExpression(node);
  while (true) {
    if (expr.type === "ChainExpression") {
      expr = unwrapExpression(expr.expression);
      continue;
    }
    if (expr.type === "MemberExpression") {
      expr = unwrapExpression(expr.object);
      continue;
    }
    return expr.type === "Identifier" ? expr : null;
  }
}

function segmentsEqual(left: readonly string[], right: readonly string[]): boolean {
  return left.length === right.length && left.every((segment, index) => segment === right[index]);
}
