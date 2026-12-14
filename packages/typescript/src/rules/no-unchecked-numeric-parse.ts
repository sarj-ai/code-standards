/**
 * @fileoverview no-unchecked-numeric-parse — validate parsed numeric strings with Number.isFinite or Number.isNaN before using the result.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import {
  type TsrsFile,
  type TsrsRequest,
  type TsrsServices,
  type TsrsSymbol,
  type TsrsType,
  type TsrsTypeFlags,
  tsrsServices,
} from "../utils/tsrs-services.js";
import { ZOD_SCHEMA_NAME_RE } from "../utils/zod.js";

const NAME = "no-unchecked-numeric-parse";
const MAX_SOURCE_LENGTH = 200_000;
const MAX_ALIAS_DEPTH = 6;
const MAX_WRAPPER_HOPS = 6;
const GLOBAL_PARSERS: ReadonlySet<string> = new Set(["parseInt", "parseFloat", "Number"]);
const NUMBER_PARSERS: ReadonlySet<string> = new Set(["parseInt", "parseFloat"]);
const GLOBAL_VALIDATORS: ReadonlySet<string> = new Set(["isNaN", "isFinite"]);
const NUMBER_VALIDATORS: ReadonlySet<string> = new Set(["isFinite", "isNaN", "isSafeInteger", "isInteger"]);
const SEARCH_PARAM_TYPES: ReadonlySet<string> = new Set(["URLSearchParams", "ReadonlyURLSearchParams"]);
const NUMBER_FORMAT_METHODS: ReadonlySet<string> = new Set(["toFixed", "toPrecision", "toExponential"]);
const TRIM_METHODS: ReadonlySet<string> = new Set(["trim", "trimStart", "trimEnd"]);
const PAD_METHODS: ReadonlySet<string> = new Set(["padStart", "padEnd"]);
const MATCH_ALL_ITERATORS: ReadonlySet<string> = new Set(["map", "flatMap", "forEach"]);
const REPLACE_METHODS: ReadonlySet<string> = new Set(["replace", "replaceAll"]);
const ARITHMETIC_OPS: ReadonlySet<string> = new Set(["+", "-", "*", "/", "%", "**"]);
const NAN_FALSE_RELATIONAL_OPS: ReadonlySet<string> = new Set([">", ">=", "<", "<=", "==="]);
const NAN_PRESERVING_MATH_METHODS: ReadonlySet<string> = new Set(["round", "floor", "ceil", "trunc", "abs"]);
const SCHEMA_PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "safeParse", "parseAsync", "safeParseAsync"]);
const NON_SCHEMA_RECEIVERS: ReadonlySet<string> = new Set([
  "JSON",
  "Date",
  "URL",
  "path",
  "qs",
  "querystring",
  "Number",
  "Intl",
]);
const NUMERIC_STRING_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/iu;
const DECIMAL_REGEX_RE = /\\d|\[[0-9]-[0-9]\]/u;
const HEX_REGEX_RE = /\[[^\]]*(?:0-9[^\]]*a-f|a-f[^\]]*0-9)/iu;
const DIGITS_ONLY_RE = /^\d*$/u;
const NON_EMPTY_DIGITS_OR_WS_RE = /^(?:\d+|\s+)$/u;
const LITERAL_PREFIX_RE = /^[A-Za-z0-9_:/#@.-]+$/u;
const QUANTIFIER_OR_ALT_START_RE = /^[?*+{|]/u;
const SCHEMA_SUFFIX_RE = /schema$/iu;

interface SymbolRequests {
  readonly getNonNullableType: { gen(type: TsrsType): TsrsRequest<TsrsType> };
}

export interface TypeSymbols {
  readonly getSymbol: { gen(): TsrsRequest<TsrsSymbol | undefined> };
  readonly getAliasSymbol: { gen(): TsrsRequest<TsrsSymbol | undefined> };
}

interface Candidate {
  readonly call: ESTree.CallExpression;
  readonly arg: Node;
  readonly searchParamReceiver: Node | null;
  readonly formattedNumberReceiver: Node | null;
  readonly parserName: string;
  readonly isNumberCoercion: boolean;
}

interface AssignedTarget {
  readonly identifier: Identifier;
  readonly initEnd: number;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Validate parsed numeric strings with Number.isFinite or Number.isNaN before using the result.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noUncheckedNumericParse:
        "`{{parser}}(...)` returns `NaN` on malformed input, which silently propagates through arithmetic, comparisons, and serialization. Validate the result with `Number.isFinite(...)`, `Number.isNaN(...)`, or `Number.isSafeInteger(...)` before using it.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];
    let hasRegexTest = false;
    let hasRegexSource = false;
    let blockEarlyExits = new Map<Node, readonly Extract<Node, { type: "IfStatement" }>[]>();

    return {
      before() {
        tsrs = null;
        candidates = [];
        hasRegexTest = false;
        hasRegexSource = false;
        blockEarlyExits = new Map();
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          isTestFile(file) ||
          isGeneratedFile(file, source.text) ||
          (!source.text.includes("parseInt") && !source.text.includes("parseFloat") && !source.text.includes("Number("))
        ) {
          return false;
        }
        hasRegexTest = source.text.includes(".test(");
        hasRegexSource = source.text.includes("/") || source.text.includes("RegExp");
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.optional) return;
        const source = context.sourceCode;
        const [firstArg] = node.arguments;
        if (firstArg === undefined || firstArg.type === "SpreadElement" || !isNumericParser(source, node.callee)) {
          return;
        }
        const parserName = source.getText(node.callee);
        if (
          isStaticFiniteNumericString(firstArg) ||
          isProvenNumericInput(firstArg, node, source, {
            allowHex: hasHexRadix(node, parserName),
            hasRegexTest,
            hasRegexSource,
            blockEarlyExits,
          }) ||
          isResultValidated(node, source)
        ) {
          return;
        }
        candidates.push({
          call: node,
          arg: firstArg,
          searchParamReceiver: extractSearchParamReceiver(firstArg),
          formattedNumberReceiver: extractFormattedNumberReceiver(firstArg, source),
          parserName,
          isNumberCoercion: parserName === "Number",
        });
      },
      "Program:exit"() {
        const current = candidates;
        candidates = [];
        blockEarlyExits = new Map();
        if (tsrs === null || current.length === 0) return;
        const matched = tsrs.run((file) => resolveCandidates(file, current));
        if (matched === null) return;
        for (const [index, candidate] of current.entries()) {
          if (matched[index] !== true) continue;
          context.report({
            node: candidate.call,
            messageId: "noUncheckedNumericParse",
            data: { parser: candidate.parserName },
          });
        }
      },
    };
  },
});

function resolveCandidates(file: TsrsFile, current: readonly Candidate[]): boolean[] {
  const results = Array.from({ length: current.length }, () => false);
  const spEntries = current.flatMap((item, idx) =>
    item.searchParamReceiver === null ? [] : [{ idx, node: item.searchParamReceiver }],
  );
  const fmtEntries = current.flatMap((item, idx) =>
    item.formattedNumberReceiver === null ? [] : [{ idx, node: item.formattedNumberReceiver }],
  );

  const exempted = new Set<number>();
  if (spEntries.length > 0 || fmtEntries.length > 0) {
    const preTypes = file.typesOf([
      ...spEntries.map((entry) => entry.node),
      ...fmtEntries.map((entry) => entry.node),
    ]);
    const spTypes = preTypes.slice(0, spEntries.length);
    const fmtTypes = preTypes.slice(spEntries.length);
    for (const idx of resolveSearchParamIndices(file, spEntries, spTypes)) exempted.add(idx);
    const fmtUnionMap = batchUnionMembers(file, fmtTypes);
    for (const [i, entry] of fmtEntries.entries()) {
      if (isNumberOnlyType(file.flags, fmtTypes[i], fmtUnionMap)) exempted.add(entry.idx);
    }
  }

  const remaining = current.flatMap((item, idx) => (exempted.has(idx) ? [] : [{ idx, item }]));
  if (remaining.length === 0) return results;
  const argTypes = file.typesOf(remaining.map((entry) => entry.item.arg));
  const argUnionMap = batchUnionMembers(file, argTypes);
  for (const [i, entry] of remaining.entries()) {
    results[entry.idx] = isUnboundedStringType(file.flags, argTypes[i], argUnionMap, entry.item.isNumberCoercion);
  }
  return results;
}

function batchUnionMembers(
  file: TsrsFile,
  types: readonly (TsrsType | undefined)[],
): Map<TsrsType, readonly TsrsType[]> {
  const unionSet = new Set<TsrsType>();
  for (const type of types) {
    if (type?.isUnionType() === true) unionSet.add(type);
  }
  const unions = [...unionSet];
  const expanded = file.batch(unions.map((union) => union.getTypes.gen()));
  return new Map(unions.map((union, i) => [union, expanded[i] ?? []]));
}

function resolveSearchParamIndices(
  file: TsrsFile,
  entries: readonly { readonly idx: number; readonly node: Node }[],
  types: readonly (TsrsType | undefined)[],
): Set<number> {
  const owned = new Set<number>();
  const uniqueTypes = [...new Set(types.filter((type) => type !== undefined))];
  if (uniqueTypes.length === 0) return owned;
  const checker = file.checker as unknown as SymbolRequests;
  const nonNullable = file.batch(uniqueTypes.map((type) => checker.getNonNullableType.gen(type))) as unknown as TypeSymbols[];
  const symbols = file.batch(nonNullable.flatMap((type) => [type.getSymbol.gen(), type.getAliasSymbol.gen()]));
  const isSearchParam = new Map<TsrsType, boolean>();
  for (const [i, type] of uniqueTypes.entries()) {
    const symbol = symbols[2 * i] ?? symbols[2 * i + 1];
    isSearchParam.set(type, symbol !== undefined && SEARCH_PARAM_TYPES.has(symbol.name));
  }
  for (const [i, entry] of entries.entries()) {
    const type = types[i];
    if (type !== undefined && isSearchParam.get(type) === true) {
      owned.add(entry.idx);
    }
  }
  return owned;
}

function isNumberOnlyType(
  flags: TsrsTypeFlags,
  type: TsrsType | undefined,
  unionMap: ReadonlyMap<TsrsType, readonly TsrsType[]>,
): boolean {
  if (type === undefined || (type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  const members = unionMap.get(type) ?? [type];
  return members.length > 0 && members.every((member) => (member.flags & flags.NumberLike) !== 0);
}

function isUnboundedStringType(
  flags: TsrsTypeFlags,
  type: TsrsType | undefined,
  unionMap: ReadonlyMap<TsrsType, readonly TsrsType[]>,
  strictStringOnly: boolean,
): boolean {
  if (type === undefined || (type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  const members = unionMap.get(type) ?? [type];
  const nullish = flags.Null | flags.Undefined;
  let hasUnboundedString = false;
  for (const member of members) {
    if ((member.flags & nullish) !== 0) continue;
    if ((member.flags & (flags.String | flags.TemplateLiteral | flags.StringMapping)) !== 0) {
      hasUnboundedString = true;
      continue;
    }
    if (member.isStringLiteralType()) {
      if (!NUMERIC_STRING_RE.test(String(member.value).trim())) hasUnboundedString = true;
      continue;
    }
    if (strictStringOnly) return false;
  }
  return hasUnboundedString;
}

function isNumericParser(source: SourceCode, callee: Node): boolean {
  const unwrapped = unwrapExpression(callee);
  if (unwrapped.type === "Identifier") {
    return GLOBAL_PARSERS.has(unwrapped.name) && isUnshadowedGlobal(source, unwrapped);
  }
  return (
    unwrapped.type === "MemberExpression" &&
    !unwrapped.computed &&
    unwrapped.object.type === "Identifier" &&
    unwrapped.object.name === "Number" &&
    unwrapped.property.type === "Identifier" &&
    NUMBER_PARSERS.has(unwrapped.property.name) &&
    isUnshadowedGlobal(source, unwrapped.object)
  );
}

function hasHexRadix(call: ESTree.CallExpression, parserName: string): boolean {
  if (parserName !== "parseInt" && parserName !== "Number.parseInt") return false;
  const radix = call.arguments[1];
  return radix !== undefined && radix.type !== "SpreadElement" && staticValue(radix)?.value === 16;
}

interface ProvenInputContext {
  readonly allowHex: boolean;
  readonly hasRegexTest: boolean;
  readonly hasRegexSource: boolean;
  readonly blockEarlyExits: Map<Node, readonly Extract<Node, { type: "IfStatement" }>[]>;
}

function isProvenNumericInput(
  arg: Node,
  call: ESTree.CallExpression,
  source: SourceCode,
  ctx: ProvenInputContext,
): boolean {
  const coreArg = stripNullishFallback(arg);
  return (
    isNumberInputTargetValue(coreArg, call) ||
    (ctx.hasRegexTest && isGuardedByNumericRegexTest(coreArg, call, source, ctx)) ||
    (ctx.hasRegexSource && isNumericRegexCapture(coreArg, source, ctx.allowHex, 0))
  );
}

function isNumberInputTargetValue(arg: Node, call: ESTree.CallExpression): boolean {
  if (arg.type !== "MemberExpression" || getPropertyName(arg) !== "value") return false;
  const obj = unwrapExpression(arg.object);
  if (obj.type !== "MemberExpression") return false;
  const targetProp = getPropertyName(obj);
  if (targetProp !== "target" && targetProp !== "currentTarget") return false;
  let current: Node | null = parentOf(call);
  while (current !== null) {
    if (current.type === "JSXOpeningElement" || current.type === "JSXElement") {
      const opening = current.type === "JSXElement" ? current.openingElement : current;
      const hasNumberType = opening.attributes.some(
        (attr) =>
          attr.type === "JSXAttribute" &&
          attr.name.type === "JSXIdentifier" &&
          attr.name.name === "type" &&
          attr.value?.type === "Literal" &&
          attr.value.value === "number",
      );
      if (hasNumberType) return true;
    }
    current = parentOf(current);
  }
  return false;
}

function isGuardedByNumericRegexTest(
  coreArg: Node,
  call: ESTree.CallExpression,
  source: SourceCode,
  ctx: ProvenInputContext,
): boolean {
  if (isGuardedByRegexForTarget(coreArg, call, source, ctx, 0)) return true;
  if (coreArg.type !== "CallExpression" || coreArg.optional) return false;
  const callee = unwrapExpression(coreArg.callee);
  if (callee.type !== "MemberExpression" || callee.computed) return false;
  const method = getPropertyName(callee);
  if (method !== null && TRIM_METHODS.has(method) && coreArg.arguments.length === 0) {
    return isGuardedByRegexForTarget(unwrapExpression(callee.object), call, source, ctx, 0);
  }
  if (method === "slice") {
    const [startArg, extra] = coreArg.arguments;
    const startValue =
      startArg !== undefined && extra === undefined && startArg.type !== "SpreadElement"
        ? staticValue(startArg)?.value
        : null;
    if (typeof startValue === "number" && Number.isInteger(startValue) && startValue >= 1) {
      return isGuardedByRegexForTarget(unwrapExpression(callee.object), call, source, ctx, startValue);
    }
  }
  return false;
}

function isGuardedByRegexForTarget(
  target: Node,
  call: ESTree.CallExpression,
  source: SourceCode,
  ctx: ProvenInputContext,
  prefixLength: number,
): boolean {
  let cachedText: string | null = null;
  const getTargetText = (): string => {
    cachedText ??= source.getText(target);
    return cachedText;
  };
  let current: Node | null = call;
  while (current !== null) {
    const parent = parentOf(current);
    if (parent === null) break;
    if (
      isPositiveRegexGuardParent(parent, current, getTargetText, source, ctx.allowHex, prefixLength) ||
      isNegatedRegexGuardParent(parent, current, getTargetText, source, ctx.allowHex, prefixLength) ||
      (parent.type === "BlockStatement" &&
        hasPrecedingNegatedRegexGuard(parent, current, target, call, getTargetText, source, ctx, prefixLength))
    ) {
      return true;
    }
    if (isFunctionNode(parent)) break;
    current = parent;
  }
  return false;
}

function isPositiveRegexGuardParent(
  parent: Node,
  current: Node,
  getTargetText: () => string,
  source: SourceCode,
  allowHex: boolean,
  prefixLength: number,
): boolean {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
    return parent.consequent === current && testsNumericRegexOn(parent.test, getTargetText, source, allowHex, prefixLength);
  }
  return (
    parent.type === "LogicalExpression" &&
    parent.operator === "&&" &&
    parent.right === current &&
    testsNumericRegexOn(parent.left, getTargetText, source, allowHex, prefixLength)
  );
}

function isNegatedRegexGuardParent(
  parent: Node,
  current: Node,
  getTargetText: () => string,
  source: SourceCode,
  allowHex: boolean,
  prefixLength: number,
): boolean {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
    return (
      parent.alternate === current && testsNegatedNumericRegexOn(parent.test, getTargetText, source, allowHex, prefixLength)
    );
  }
  return (
    parent.type === "LogicalExpression" &&
    parent.operator === "||" &&
    parent.right === current &&
    testsNegatedNumericRegexOn(parent.left, getTargetText, source, allowHex, prefixLength)
  );
}

function hasPrecedingNegatedRegexGuard(
  block: Extract<Node, { type: "BlockStatement" }>,
  currentStmt: Node,
  target: Node,
  call: ESTree.CallExpression,
  getTargetText: () => string,
  source: SourceCode,
  ctx: ProvenInputContext,
  prefixLength: number,
): boolean {
  let earlyExits = ctx.blockEarlyExits.get(block);
  if (earlyExits === undefined) {
    const found: Extract<Node, { type: "IfStatement" }>[] = [];
    for (const stmt of block.body) {
      if (stmt.type === "IfStatement" && stmt.alternate === null && unconditionallyTerminates(stmt.consequent)) {
        found.push(stmt);
      }
    }
    earlyExits = found;
    ctx.blockEarlyExits.set(block, earlyExits);
  }
  const currentStart = currentStmt.range[0];
  for (const stmt of earlyExits) {
    if (stmt.range[0] >= currentStart) break;
    if (
      testsNegatedNumericRegexOn(stmt.test, getTargetText, source, ctx.allowHex, prefixLength) &&
      !isReassignedBetween(target, stmt.range[1], call.range[0], source)
    ) {
      return true;
    }
  }
  return false;
}

function isReassignedBetween(target: Node, start: number, end: number, source: SourceCode): boolean {
  if (target.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(target), target.name);
  if (variable === null) return false;
  return variable.references.some(
    (ref) => ref.isWrite() && ref.identifier.range[0] >= start && ref.identifier.range[0] < end,
  );
}

function testsNegatedNumericRegexOn(
  test: Node,
  getTargetText: () => string,
  source: SourceCode,
  allowHex: boolean,
  prefixLength: number,
): boolean {
  const expr = unwrapExpression(test);
  if (expr.type === "LogicalExpression" && expr.operator === "||") {
    return (
      testsNegatedNumericRegexOn(expr.left, getTargetText, source, allowHex, prefixLength) ||
      testsNegatedNumericRegexOn(expr.right, getTargetText, source, allowHex, prefixLength)
    );
  }
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return testsNumericRegexOn(expr.argument, getTargetText, source, allowHex, prefixLength);
  }
  return false;
}

function testsNumericRegexOn(
  test: Node,
  getTargetText: () => string,
  source: SourceCode,
  allowHex: boolean,
  prefixLength: number,
): boolean {
  const expr = unwrapExpression(test);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return (
      testsNumericRegexOn(expr.left, getTargetText, source, allowHex, prefixLength) ||
      testsNumericRegexOn(expr.right, getTargetText, source, allowHex, prefixLength)
    );
  }
  if (expr.type !== "CallExpression") return false;
  const [arg, extra] = expr.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return false;
  const callee = unwrapExpression(expr.callee);
  if (
    callee.type !== "MemberExpression" ||
    getPropertyName(callee) !== "test" ||
    source.getText(stripNullishFallback(arg)) !== getTargetText()
  ) {
    return false;
  }
  const pattern = resolveRegexPattern(callee.object, source, 0);
  if (pattern === null) return false;
  return prefixLength > 0
    ? isAnchoredPrefixNumericPattern(pattern, prefixLength, allowHex)
    : isNumericRegexPattern(pattern, allowHex);
}

function isAnchoredPrefixNumericPattern(pattern: string, prefixLength: number, allowHex: boolean): boolean {
  if (!pattern.startsWith("^") || !pattern.endsWith("$")) return false;
  const inner = pattern.slice(1, -1);
  if (inner.length <= prefixLength) return false;
  const prefix = inner.slice(0, prefixLength);
  const suffix = inner.slice(prefixLength);
  return (
    LITERAL_PREFIX_RE.test(prefix) &&
    !QUANTIFIER_OR_ALT_START_RE.test(suffix) &&
    isNumericRegexPattern(suffix, allowHex)
  );
}

function isNumericRegexCapture(node: Node, source: SourceCode, allowHex: boolean, depth: number): boolean {
  if (depth > MAX_ALIAS_DEPTH) return false;
  const expr = unwrapChain(node);
  const directPattern = regexPatternFromMatchExpr(expr, source, depth);
  if (directPattern !== null && isNumericRegexPattern(directPattern, allowHex)) return true;

  if (expr.type === "LogicalExpression") {
    return isNumericRegexCaptureFromLogical(expr, source, allowHex, depth);
  }
  if (expr.type === "ConditionalExpression") {
    return isNumericRegexCaptureFromConditional(expr, source, allowHex, depth);
  }
  if (expr.type === "TemplateLiteral") {
    return isNumericRegexCaptureFromTemplate(expr, source, allowHex, depth);
  }
  if (expr.type === "CallExpression") {
    return isDigitPreservingCallOnCapture(expr, source, allowHex, depth);
  }
  if (expr.type === "MemberExpression") {
    return isNumericRegexCapture(expr.object, source, allowHex, depth + 1);
  }
  if (expr.type === "Identifier") {
    return isNumericRegexCaptureIdentifier(expr, source, allowHex, depth);
  }
  return false;
}

function isNumericRegexCaptureFromLogical(
  expr: Extract<Node, { type: "LogicalExpression" }>,
  source: SourceCode,
  allowHex: boolean,
  depth: number,
): boolean {
  if ((expr.operator === "??" || expr.operator === "||") && isSafeEmptyOrNumericFallback(expr.right, source)) {
    return isNumericRegexCapture(expr.left, source, allowHex, depth + 1);
  }
  if (expr.operator === "&&") {
    return isNumericRegexCapture(expr.right, source, allowHex, depth + 1);
  }
  return false;
}

function isNumericRegexCaptureFromConditional(
  expr: Extract<Node, { type: "ConditionalExpression" }>,
  source: SourceCode,
  allowHex: boolean,
  depth: number,
): boolean {
  if (isSafeEmptyOrNumericFallback(expr.consequent, source)) {
    return isNumericRegexCapture(expr.alternate, source, allowHex, depth + 1);
  }
  if (isSafeEmptyOrNumericFallback(expr.alternate, source)) {
    return isNumericRegexCapture(expr.consequent, source, allowHex, depth + 1);
  }
  return (
    isNumericRegexCapture(expr.consequent, source, allowHex, depth + 1) &&
    isNumericRegexCapture(expr.alternate, source, allowHex, depth + 1)
  );
}

function isNumericRegexCaptureFromTemplate(
  expr: Extract<Node, { type: "TemplateLiteral" }>,
  source: SourceCode,
  allowHex: boolean,
  depth: number,
): boolean {
  return (
    expr.expressions.length > 0 &&
    expr.quasis.every((quasi) => DIGITS_ONLY_RE.test(quasi.value.cooked ?? quasi.value.raw)) &&
    expr.expressions.every((sub) => isNumericRegexCapture(sub, source, allowHex, depth + 1))
  );
}

function isDigitPreservingCallOnCapture(
  expr: ESTree.CallExpression,
  source: SourceCode,
  allowHex: boolean,
  depth: number,
): boolean {
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "MemberExpression" || callee.computed) return false;
  const method = getPropertyName(callee);
  if (method !== null && TRIM_METHODS.has(method) && expr.arguments.length === 0) {
    return isNumericRegexCapture(callee.object, source, allowHex, depth + 1);
  }
  if (method !== null && PAD_METHODS.has(method) && (expr.arguments.length === 1 || expr.arguments.length === 2)) {
    const padArg = expr.arguments[1];
    if (padArg === undefined) return isNumericRegexCapture(callee.object, source, allowHex, depth + 1);
    if (padArg.type === "SpreadElement") return false;
    const padVal = staticValue(padArg)?.value;
    return (
      typeof padVal === "string" &&
      NON_EMPTY_DIGITS_OR_WS_RE.test(padVal) &&
      isNumericRegexCapture(callee.object, source, allowHex, depth + 1)
    );
  }
  return false;
}

function isNumericRegexCaptureIdentifier(
  id: Identifier,
  source: SourceCode,
  allowHex: boolean,
  depth: number,
): boolean {
  const variable = findVariable(source.getScope(id), id.name);
  const [def, extra] = variable?.defs ?? [];
  if (def === undefined || extra !== undefined) return false;
  if (def.type === "Variable") {
    const decl = def.node as ESTree.VariableDeclarator;
    if (decl.init !== null) return isNumericRegexCapture(decl.init, source, allowHex, depth + 1);
    const forOfRight = forOfRightOf(decl);
    if (forOfRight === null) return false;
    const pattern = regexPatternFromMatchExpr(forOfRight, source, depth + 1);
    return pattern !== null && isNumericRegexPattern(pattern, allowHex);
  }
  if (def.type === "Parameter") {
    return isNumericRegexCaptureParam(def.name, source, allowHex, depth);
  }
  return false;
}

function isNumericRegexCaptureParam(
  paramId: Identifier,
  source: SourceCode,
  allowHex: boolean,
  depth: number,
): boolean {
  const fn = enclosingFunctionOfParam(paramId);
  if (fn === null) return false;
  const paramIndex = fn.params.findIndex((param) => param === paramId || (param.type === "AssignmentPattern" && param.left === paramId));
  if (paramIndex < 0) return false;
  const call = parentOf(outerExpression(fn));
  if (call === null || call.type !== "CallExpression") return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  if (method !== null && REPLACE_METHODS.has(method) && call.arguments[1] === outerExpression(fn)) {
    const firstArg = call.arguments[0];
    if (firstArg === undefined || firstArg.type === "SpreadElement") return false;
    const pattern = resolveRegexPattern(firstArg, source, 0);
    return pattern !== null && isNumericRegexPattern(pattern, allowHex);
  }
  if (method !== null && MATCH_ALL_ITERATORS.has(method) && call.arguments[0] === outerExpression(fn) && paramIndex === 0) {
    const pattern = regexPatternFromMatchExpr(callee.object, source, depth + 1);
    if (pattern !== null && isNumericRegexPattern(pattern, allowHex)) return true;
    const spreadTarget = singleSpreadArrayTarget(callee.object);
    if (spreadTarget !== null) return isNumericRegexCapture(spreadTarget, source, allowHex, depth + 1);
  }
  return false;
}

function enclosingFunctionOfParam(
  paramId: Identifier,
): ESTree.ArrowFunctionExpression | ESTree.Function | null {
  let current: Node | null = parentOf(paramId);
  if (current?.type === "AssignmentPattern") current = parentOf(current);
  if (current?.type === "ArrowFunctionExpression" || current?.type === "FunctionExpression") return current;
  return null;
}

function regexPatternFromMatchExpr(node: Node, source: SourceCode, depth: number): string | null {
  if (depth > MAX_ALIAS_DEPTH) return null;
  const expr = unwrapChain(node);
  switch (expr.type) {
    case "LogicalExpression":
    case "ConditionalExpression":
      return regexPatternFromBranchExpr(expr, source, depth);
    case "ArrayExpression": {
      const spreadTarget = singleSpreadArrayTarget(expr);
      return spreadTarget === null ? null : regexPatternFromMatchExpr(spreadTarget, source, depth + 1);
    }
    case "MemberExpression": {
      const prop = getPropertyName(expr);
      return prop === "groups" || expr.computed ? regexPatternFromMatchExpr(expr.object, source, depth + 1) : null;
    }
    case "Identifier":
      return regexPatternFromIdentifier(expr, source, depth);
    case "CallExpression":
      return regexPatternFromCallExpr(expr, source, depth);
    default:
      return null;
  }
}

function regexPatternFromBranchExpr(
  expr: Extract<Node, { type: "LogicalExpression" | "ConditionalExpression" }>,
  source: SourceCode,
  depth: number,
): string | null {
  if (expr.type === "LogicalExpression") {
    if ((expr.operator === "??" || expr.operator === "||") && isSafeEmptyOrNumericFallback(expr.right, source)) {
      return regexPatternFromMatchExpr(expr.left, source, depth + 1);
    }
    return expr.operator === "&&" ? regexPatternFromMatchExpr(expr.right, source, depth + 1) : null;
  }
  if (isSafeEmptyOrNumericFallback(expr.consequent, source)) {
    return regexPatternFromMatchExpr(expr.alternate, source, depth + 1);
  }
  if (isSafeEmptyOrNumericFallback(expr.alternate, source)) {
    return regexPatternFromMatchExpr(expr.consequent, source, depth + 1);
  }
  return null;
}

function regexPatternFromIdentifier(id: Identifier, source: SourceCode, depth: number): string | null {
  const variable = findVariable(source.getScope(id), id.name);
  const [def, extra] = variable?.defs ?? [];
  if (def === undefined || extra !== undefined) return null;
  if (def.type === "Variable") {
    const decl = def.node as ESTree.VariableDeclarator;
    if (decl.init !== null) return regexPatternFromMatchExpr(decl.init, source, depth + 1);
    const forOfRight = forOfRightOf(decl);
    return forOfRight === null ? null : regexPatternFromMatchExpr(forOfRight, source, depth + 1);
  }
  if (def.type === "Parameter") {
    const fn = enclosingFunctionOfParam(def.name);
    if (fn === null || fn.params[0] !== def.name) return null;
    const call = parentOf(outerExpression(fn));
    if (call === null || call.type !== "CallExpression" || call.arguments[0] !== outerExpression(fn)) return null;
    const callee = unwrapExpression(call.callee);
    if (callee.type !== "MemberExpression") return null;
    const method = getPropertyName(callee);
    if (method !== null && MATCH_ALL_ITERATORS.has(method)) {
      return regexPatternFromMatchExpr(callee.object, source, depth + 1);
    }
  }
  return null;
}

function regexPatternFromCallExpr(expr: ESTree.CallExpression, source: SourceCode, depth: number): string | null {
  const [arg, extra] = expr.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return null;
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "MemberExpression") return null;
  switch (getPropertyName(callee)) {
    case "at":
      return regexPatternFromMatchExpr(callee.object, source, depth + 1);
    case "exec":
      return resolveRegexPattern(callee.object, source, 0);
    case "match":
    case "matchAll":
      return resolveRegexPattern(arg, source, 0);
    case "from":
      return callee.object.type === "Identifier" && callee.object.name === "Array"
        ? regexPatternFromMatchExpr(arg, source, depth + 1)
        : null;
    default:
      return null;
  }
}

function forOfRightOf(decl: ESTree.VariableDeclarator): Node | null {
  const varDecl = parentOf(decl);
  if (varDecl === null || varDecl.type !== "VariableDeclaration") return null;
  const forOf = parentOf(varDecl);
  return forOf !== null && forOf.type === "ForOfStatement" && forOf.left === varDecl ? forOf.right : null;
}

function singleSpreadArrayTarget(node: Node): Node | null {
  const expr = unwrapExpression(node);
  if (expr.type !== "ArrayExpression" || expr.elements.length !== 1) return null;
  const [only] = expr.elements;
  return only?.type === "SpreadElement" ? only.argument : null;
}

function isSafeEmptyOrNumericFallback(node: Node, source: SourceCode): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Literal") {
    return expr.value === null || expr.value === "" || isStaticFiniteNumericString(expr);
  }
  if (expr.type === "Identifier" && expr.name === "undefined") {
    return isUnshadowedGlobal(source, expr);
  }
  if (expr.type === "ArrayExpression") {
    return expr.elements.every(
      (element) =>
        element === null || (element.type !== "SpreadElement" && isSafeEmptyOrNumericFallback(element, source)),
    );
  }
  return isStaticFiniteNumericString(expr);
}

function resolveRegexPattern(node: Node, source: SourceCode, depth: number): string | null {
  if (depth > MAX_ALIAS_DEPTH) return null;
  const expr = unwrapExpression(node);
  if (expr.type === "Literal" && "regex" in expr && expr.regex !== undefined) {
    return (expr.regex as { readonly pattern: string }).pattern;
  }
  if (expr.type === "NewExpression" || expr.type === "CallExpression") {
    return regexPatternFromConstructor(expr, source);
  }
  if (expr.type === "Identifier") {
    const init = singleVariableInit(expr, source);
    if (init !== null) return resolveRegexPattern(init, source, depth + 1);
  }
  return null;
}

function regexPatternFromConstructor(
  expr: ESTree.CallExpression | Extract<Node, { type: "NewExpression" }>,
  source: SourceCode,
): string | null {
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "Identifier" || callee.name !== "RegExp" || !isUnshadowedGlobal(source, callee)) return null;
  const firstArg = expr.arguments[0];
  if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
  const arg = unwrapExpression(firstArg);
  const evaluated = staticValue(arg);
  if (evaluated !== null && typeof evaluated.value === "string") return evaluated.value;
  if (arg.type === "TemplateLiteral") {
    return arg.quasis.map((quasi) => quasi.value.cooked ?? quasi.value.raw).join("");
  }
  if (arg.type === "TaggedTemplateExpression" && isStringRawTag(arg.tag, source)) {
    return arg.quasi.quasis.map((quasi) => quasi.value.raw).join("");
  }
  return null;
}

function isStringRawTag(tag: Node, source: SourceCode): boolean {
  const expr = unwrapExpression(tag);
  return (
    expr.type === "MemberExpression" &&
    !expr.computed &&
    expr.object.type === "Identifier" &&
    expr.object.name === "String" &&
    expr.property.type === "Identifier" &&
    expr.property.name === "raw" &&
    isUnshadowedGlobal(source, expr.object)
  );
}

function singleVariableInit(id: Identifier, source: SourceCode): Node | null {
  const variable = findVariable(source.getScope(id), id.name);
  const [def, extra] = variable?.defs ?? [];
  if (def === undefined || extra !== undefined || def.type !== "Variable") return null;
  return (def.node as ESTree.VariableDeclarator).init;
}

function isNumericRegexPattern(pattern: string, allowHex: boolean): boolean {
  return DECIMAL_REGEX_RE.test(pattern) || (allowHex && HEX_REGEX_RE.test(pattern));
}

function extractSearchParamReceiver(argument: Node): Node | null {
  let value: Node = unwrapExpression(argument);
  if (value.type === "AwaitExpression") value = unwrapExpression(value.argument);
  if (value.type === "LogicalExpression" && value.operator === "??") value = unwrapExpression(value.left);
  if (value.type === "ChainExpression") value = value.expression;
  if (
    value.type !== "CallExpression" ||
    value.callee.type !== "MemberExpression" ||
    value.callee.computed ||
    value.callee.property.type !== "Identifier" ||
    value.callee.property.name !== "get"
  ) {
    return null;
  }
  return value.callee.object;
}

function extractFormattedNumberReceiver(argument: Node, source: SourceCode): Node | null {
  const expr = unwrapChain(argument);
  if (expr.type !== "CallExpression" || expr.optional) return null;
  const callee = unwrapExpression(expr.callee);
  if (callee.type === "MemberExpression" && !callee.computed && !callee.optional) {
    if (callee.property.type === "Identifier" && NUMBER_FORMAT_METHODS.has(callee.property.name)) {
      return callee.object;
    }
    return null;
  }
  if (callee.type === "Identifier" && callee.name === "String" && isUnshadowedGlobal(source, callee)) {
    const [first, extra] = expr.arguments;
    if (first !== undefined && extra === undefined && first.type !== "SpreadElement") {
      return first;
    }
  }
  return null;
}

function isResultValidated(call: ESTree.CallExpression, source: SourceCode): boolean {
  const subject = outerExpression(call);
  const parent = parentOf(subject);
  if (parent === null) return false;
  if (
    isValidationCallArgument(subject, parent, source) ||
    (parent.type === "LogicalExpression" && parent.operator === "||" && parent.left === subject) ||
    (parent.type === "BinaryExpression" && isNanSafeRelationalTest(parent)) ||
    isPassedToSchemaValidator(subject, source) ||
    isDestructuredMapValidated(subject, source)
  ) {
    return true;
  }
  const target = assignedTarget(subject, parent, source, 0);
  return target !== null && isVariableValidatedBeforeUse(target.identifier, target.initEnd, source);
}

function isDestructuredMapValidated(subject: Node, source: SourceCode): boolean {
  const fn = enclosingSingleExprCallback(subject);
  if (fn === null || fn.params.length !== 1) return false;
  const fnOuter = outerExpression(fn);
  const mapCall = parentOf(fnOuter);
  if (mapCall === null || mapCall.type !== "CallExpression" || mapCall.arguments[0] !== fnOuter) return false;
  const callee = unwrapExpression(mapCall.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "map") return false;
  const decl = parentOf(outerExpression(mapCall));
  if (decl === null || decl.type !== "VariableDeclarator" || decl.id.type !== "ArrayPattern") return false;
  const boundIds = collectArrayPatternIdentifiers(decl.id);
  return boundIds !== null && boundIds.every((id) => isVariableValidatedBeforeUse(id, decl.range[1], source));
}

function enclosingSingleExprCallback(
  subject: Node,
): ESTree.ArrowFunctionExpression | ESTree.Function | null {
  const parent = parentOf(subject);
  if (parent === null) return null;
  if (parent.type === "ArrowFunctionExpression" && parent.body === subject) return parent;
  if (parent.type === "ReturnStatement" && parent.argument === subject) {
    const block = parentOf(parent);
    if (block?.type === "BlockStatement" && block.body.length === 1) {
      const fn = parentOf(block);
      if (fn?.type === "ArrowFunctionExpression" || fn?.type === "FunctionExpression") return fn;
    }
  }
  return null;
}

function collectArrayPatternIdentifiers(pattern: Extract<Node, { type: "ArrayPattern" }>): Identifier[] | null {
  const ids: Identifier[] = [];
  for (const element of pattern.elements) {
    if (element === null) continue;
    if (element.type === "Identifier") {
      ids.push(element);
      continue;
    }
    if (element.type === "AssignmentPattern" && element.left.type === "Identifier") {
      ids.push(element.left);
      continue;
    }
    return null;
  }
  return ids.length > 0 ? ids : null;
}

function assignedTarget(subject: Node, parent: Node, source: SourceCode, depth: number): AssignedTarget | null {
  if (depth > MAX_WRAPPER_HOPS) return null;
  if (parent.type === "VariableDeclarator" && parent.init === subject && parent.id.type === "Identifier") {
    return { identifier: parent.id, initEnd: parent.range[1] };
  }
  if (parent.type === "AssignmentExpression" && parent.right === subject && parent.left.type === "Identifier") {
    return { identifier: parent.left, initEnd: parent.range[1] };
  }
  if (isNanPreservingAssignmentWrapper(subject, parent, source)) {
    const outer = outerExpression(parent);
    const grandParent = parentOf(outer);
    if (grandParent !== null) return assignedTarget(outer, grandParent, source, depth + 1);
  }
  return null;
}

function isNanPreservingAssignmentWrapper(subject: Node, parent: Node, source: SourceCode): boolean {
  if (parent.type === "ConditionalExpression") {
    return parent.consequent === subject || parent.alternate === subject;
  }
  return isNanPreservingArithmeticParent(subject, parent, source);
}

function isPassedToSchemaValidator(subject: Node, source: SourceCode): boolean {
  let current: Node = subject;
  for (let hop = 0; hop <= MAX_WRAPPER_HOPS; hop++) {
    const parent = parentOf(current);
    if (parent === null || isFunctionNode(parent)) return false;
    if (parent.type === "CallExpression" && parent.arguments.includes(current as ESTree.Expression)) {
      if (isSchemaValidationCall(parent)) return true;
      if (isNanPreservingMathCall(parent, source)) {
        current = outerExpression(parent);
        continue;
      }
      return false;
    }
    if (
      isNanPreservingArithmeticParent(current, parent, source) ||
      (parent.type === "Property" && parent.value === current) ||
      parent.type === "ObjectExpression" ||
      parent.type === "ArrayExpression"
    ) {
      current = outerExpression(parent);
      continue;
    }
    return false;
  }
  return false;
}

function isSchemaValidationCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "MemberExpression" && !callee.computed) {
    const method = getPropertyName(callee);
    if (
      method !== null &&
      ((SCHEMA_PARSE_METHODS.has(method) && isSchemaLikeReceiver(callee.object, 0)) ||
        (method.startsWith("decode") && isEffectSchemaNamespace(callee.object)))
    ) {
      return true;
    }
  }
  if (callee.type === "CallExpression") {
    const innerCallee = unwrapExpression(callee.callee);
    if (innerCallee.type === "MemberExpression" && !innerCallee.computed) {
      const method = getPropertyName(innerCallee);
      return method !== null && method.startsWith("decode") && isEffectSchemaNamespace(innerCallee.object);
    }
  }
  return false;
}

function isEffectSchemaNamespace(node: Node): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "Identifier" && (expr.name === "Schema" || SCHEMA_SUFFIX_RE.test(expr.name));
}

function isSchemaLikeReceiver(node: Node, depth: number): boolean {
  if (depth > MAX_WRAPPER_HOPS) return false;
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") {
    if (NON_SCHEMA_RECEIVERS.has(expr.name)) return false;
    return expr.name === "z" || ZOD_SCHEMA_NAME_RE.test(expr.name) || SCHEMA_SUFFIX_RE.test(expr.name);
  }
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    if (prop !== null && (ZOD_SCHEMA_NAME_RE.test(prop) || SCHEMA_SUFFIX_RE.test(prop))) return true;
    return isSchemaLikeReceiver(expr.object, depth + 1);
  }
  if (expr.type === "CallExpression") {
    return isSchemaLikeReceiver(expr.callee, depth + 1);
  }
  return false;
}

function isVariableValidatedBeforeUse(identifier: Identifier, initEnd: number, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return false;
  const reads = variable.references
    .filter((ref) => !ref.isWrite() && ref.identifier.range[0] > initEnd)
    .toSorted((a, b) => a.identifier.range[0] - b.identifier.range[0]);
  if (reads.length === 0) return true;

  for (const [index, read] of reads.entries()) {
    const id = outerExpression(read.identifier);
    const parent = parentOf(id);
    if (parent === null) return false;
    if (
      isDirectValidatingRead(id, parent, identifier.name, source) ||
      (reads.length === 1 && isSingleReadValidator(id, parent, source)) ||
      (parent.type === "BinaryExpression" &&
        isNanSafeRelationalTest(parent) &&
        isSoundRelationalGuard(parent, identifier.name, reads.slice(index + 1)))
    ) {
      return true;
    }
    if (isRelationalComparisonRead(id)) continue;
    return false;
  }
  return true;
}

function isDirectValidatingRead(id: Node, parent: Node, varName: string, source: SourceCode): boolean {
  return (
    isValidationCallArgument(id, parent, source) ||
    isSelfComparison(parent, varName) ||
    (parent.type === "LogicalExpression" && parent.operator === "||" && parent.left === id) ||
    isArrayMethodValidatorRead(id, parent, "every", source)
  );
}

function isSingleReadValidator(id: Node, parent: Node, source: SourceCode): boolean {
  return isArrayMethodValidatorRead(id, parent, "filter", source) || isPassedToSchemaValidator(id, source);
}

function isSelfComparison(parent: Node, varName: string): boolean {
  return (
    parent.type === "BinaryExpression" &&
    (parent.operator === "!==" || parent.operator === "===") &&
    parent.left.type === "Identifier" &&
    parent.right.type === "Identifier" &&
    parent.left.name === varName &&
    parent.right.name === varName
  );
}

function isArrayMethodValidatorRead(
  id: Node,
  parent: Node,
  methodName: "every" | "filter",
  source: SourceCode,
): boolean {
  if (parent.type !== "ArrayExpression" || !parent.elements.includes(id as ESTree.Expression)) return false;
  const arrOuter = outerExpression(parent);
  const member = parentOf(arrOuter);
  if (
    member === null ||
    member.type !== "MemberExpression" ||
    member.object !== arrOuter ||
    getPropertyName(member) !== methodName
  ) {
    return false;
  }
  const call = parentOf(member);
  if (call === null || call.type !== "CallExpression" || call.callee !== member) return false;
  const callback = call.arguments[0];
  if (callback === undefined || callback.type === "SpreadElement") return false;
  return isNumericValidatorCallback(callback, source);
}

function isNumericValidatorCallback(callback: Node, source: SourceCode): boolean {
  const expr = unwrapExpression(callback);
  if (expr.type === "Identifier") {
    return GLOBAL_VALIDATORS.has(expr.name) && isUnshadowedGlobal(source, expr);
  }
  if (expr.type === "MemberExpression" && !expr.computed && expr.object.type === "Identifier") {
    return (
      expr.object.name === "Number" &&
      expr.property.type === "Identifier" &&
      NUMBER_VALIDATORS.has(expr.property.name) &&
      isUnshadowedGlobal(source, expr.object)
    );
  }
  if (expr.type === "ArrowFunctionExpression" || expr.type === "FunctionExpression") {
    const firstParam = expr.params[0];
    if (firstParam?.type !== "Identifier") return false;
    return isVariableValidatedBeforeUse(firstParam, firstParam.range[1], source);
  }
  return false;
}

function isSoundRelationalGuard(
  comparison: Extract<Node, { type: "BinaryExpression" }>,
  varName: string,
  laterReads: readonly { readonly identifier: Identifier }[],
): boolean {
  const laterNonComparisons = laterReads.filter((ref) => !isRelationalComparisonRead(outerExpression(ref.identifier)));
  let current: Node = comparison;
  let parent = parentOf(current);
  while (parent !== null) {
    if (parent.type === "UnaryExpression" && parent.operator === "!") {
      current = parent;
      parent = parentOf(current);
      continue;
    }
    if (parent.type === "LogicalExpression") {
      const leftOnNan = evalOnNan(parent.left, varName);
      if (
        parent.left === current &&
        ((parent.operator === "&&" && leftOnNan === false) || (parent.operator === "||" && leftOnNan === true)) &&
        allReadsWithin(laterNonComparisons, parent.right.range)
      ) {
        return true;
      }
      current = parent;
      parent = parentOf(current);
      continue;
    }
    const testOnNan = evalOnNan(current, varName);
    return testOnNan !== null && isSoundConditionParent(parent, current, testOnNan, laterNonComparisons);
  }
  return false;
}

function evalOnNan(node: Node, varName: string): boolean | null {
  const expr = unwrapExpression(node);
  if (expr.type === "BinaryExpression") {
    return evalBinaryOnNan(expr, varName);
  }
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const inner = evalOnNan(expr.argument, varName);
    return inner === null ? null : !inner;
  }
  if (expr.type === "LogicalExpression" && (expr.operator === "&&" || expr.operator === "||")) {
    return evalLogicalOnNan(expr, varName);
  }
  return null;
}

function evalBinaryOnNan(expr: Extract<Node, { type: "BinaryExpression" }>, varName: string): boolean | null {
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  const touchesVar =
    (left.type === "Identifier" && left.name === varName) || (right.type === "Identifier" && right.name === varName);
  if (!touchesVar) return null;
  if (NAN_FALSE_RELATIONAL_OPS.has(expr.operator)) return false;
  return expr.operator === "!==" ? true : null;
}

function evalLogicalOnNan(expr: Extract<Node, { type: "LogicalExpression" }>, varName: string): boolean | null {
  const left = evalOnNan(expr.left, varName);
  const right = evalOnNan(expr.right, varName);
  if (expr.operator === "&&") {
    if (left === false || right === false) return false;
    return left === true && right === true ? true : null;
  }
  if (left === true || right === true) return true;
  return left === false && right === false ? false : null;
}

function isSoundConditionParent(
  parent: Node,
  current: Node,
  testOnNan: boolean,
  laterNonComparisons: readonly { readonly identifier: Identifier }[],
): boolean {
  if (parent.type === "IfStatement" && parent.test === current) {
    return isSoundIfRelationalGuard(parent, testOnNan, laterNonComparisons);
  }
  if (parent.type === "ConditionalExpression" && parent.test === current) {
    const guardedBranch = testOnNan ? parent.alternate : parent.consequent;
    return allReadsWithin(laterNonComparisons, guardedBranch.range);
  }
  if (parent.type === "WhileStatement" && parent.test === current) {
    return !testOnNan && allReadsWithin(laterNonComparisons, parent.body.range);
  }
  return false;
}

function isSoundIfRelationalGuard(
  ifStmt: Extract<Node, { type: "IfStatement" }>,
  negated: boolean,
  laterNonComparisons: readonly { readonly identifier: Identifier }[],
): boolean {
  if (!negated) {
    return allReadsWithin(laterNonComparisons, ifStmt.consequent.range);
  }
  if (ifStmt.alternate === null) {
    return (
      unconditionallyTerminates(ifStmt.consequent) &&
      laterNonComparisons.every((ref) => !isWithinRange(ref.identifier.range, ifStmt.consequent.range))
    );
  }
  return allReadsWithin(laterNonComparisons, ifStmt.alternate.range);
}

function allReadsWithin(
  reads: readonly { readonly identifier: Identifier }[],
  range: readonly [number, number],
): boolean {
  return reads.every((ref) => isWithinRange(ref.identifier.range, range));
}

function isWithinRange(inner: readonly [number, number], outer: readonly [number, number]): boolean {
  return inner[0] >= outer[0] && inner[1] <= outer[1];
}

function isRelationalComparisonRead(id: Node): boolean {
  const parent = parentOf(id);
  return parent !== null && parent.type === "BinaryExpression" && isNanSafeRelationalTest(parent);
}

function isNanSafeRelationalTest(expr: Extract<Node, { type: "BinaryExpression" }>): boolean {
  return NAN_FALSE_RELATIONAL_OPS.has(expr.operator) || expr.operator === "!==";
}

function isValidationCallArgument(subject: Node, parent: Node, source: SourceCode): boolean {
  if (parent.type !== "CallExpression") return false;
  const callee = unwrapExpression(parent.callee);
  if (callee.type === "Identifier") {
    return parent.arguments[0] === subject && GLOBAL_VALIDATORS.has(callee.name) && isUnshadowedGlobal(source, callee);
  }
  if (callee.type !== "MemberExpression" || callee.computed || callee.object.type !== "Identifier") return false;
  if (
    callee.object.name === "Number" &&
    callee.property.type === "Identifier" &&
    NUMBER_VALIDATORS.has(callee.property.name) &&
    isUnshadowedGlobal(source, callee.object)
  ) {
    return parent.arguments[0] === subject;
  }
  if (
    callee.object.name === "Object" &&
    getPropertyName(callee) === "is" &&
    isUnshadowedGlobal(source, callee.object) &&
    parent.arguments.length === 2
  ) {
    const [first, second] = parent.arguments;
    if (first === undefined || second === undefined || first.type === "SpreadElement" || second.type === "SpreadElement") {
      return false;
    }
    return (
      (first === subject && isNanExpression(second, source)) ||
      (second === subject && isNanExpression(first, source))
    );
  }
  return false;
}

function isNanExpression(node: Node, source: SourceCode): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier" && expr.name === "NaN") {
    return isUnshadowedGlobal(source, expr);
  }
  return (
    expr.type === "MemberExpression" &&
    !expr.computed &&
    expr.object.type === "Identifier" &&
    expr.object.name === "Number" &&
    expr.property.type === "Identifier" &&
    expr.property.name === "NaN" &&
    isUnshadowedGlobal(source, expr.object)
  );
}

function isNanPreservingArithmeticParent(subject: Node, parent: Node, source: SourceCode): boolean {
  return (
    (parent.type === "BinaryExpression" && ARITHMETIC_OPS.has(parent.operator)) ||
    (parent.type === "UnaryExpression" && (parent.operator === "+" || parent.operator === "-")) ||
    (parent.type === "CallExpression" &&
      parent.arguments.includes(subject as ESTree.Expression) &&
      isNanPreservingMathCall(parent, source))
  );
}

function isNanPreservingMathCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const callee = unwrapExpression(call.callee);
  return (
    callee.type === "MemberExpression" &&
    !callee.computed &&
    callee.object.type === "Identifier" &&
    callee.object.name === "Math" &&
    callee.property.type === "Identifier" &&
    NAN_PRESERVING_MATH_METHODS.has(callee.property.name) &&
    isUnshadowedGlobal(source, callee.object)
  );
}

function unconditionallyTerminates(node: Node): boolean {
  switch (node.type) {
    case "ReturnStatement":
    case "ThrowStatement":
    case "ContinueStatement":
    case "BreakStatement":
      return true;
    case "BlockStatement":
      return node.body.some((stmt) => unconditionallyTerminates(stmt));
    case "IfStatement":
      return (
        node.alternate !== null &&
        unconditionallyTerminates(node.consequent) &&
        unconditionallyTerminates(node.alternate)
      );
    default:
      return false;
  }
}

function isStaticFiniteNumericString(node: Node): boolean {
  const evaluated = staticValue(node);
  if (evaluated === null) return false;
  if (typeof evaluated.value === "number") return Number.isFinite(evaluated.value);
  return typeof evaluated.value === "string" && NUMERIC_STRING_RE.test(evaluated.value.trim());
}

function stripNullishFallback(node: Node): Node {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "LogicalExpression" && (unwrapped.operator === "??" || unwrapped.operator === "||")) {
    return unwrapExpression(unwrapped.left);
  }
  return unwrapped;
}

function unwrapChain(node: Node): Node {
  const expr = unwrapExpression(node);
  return expr.type === "ChainExpression" ? unwrapExpression(expr.expression) : expr;
}

function isFunctionNode(node: Node): boolean {
  return (
    node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression" ||
    node.type === "ArrowFunctionExpression"
  );
}

function isUnshadowedGlobal(source: SourceCode, node: Identifier): boolean {
  const variable = findVariable(source.getScope(node), node.name);
  return variable === null || variable.defs.length === 0;
}
