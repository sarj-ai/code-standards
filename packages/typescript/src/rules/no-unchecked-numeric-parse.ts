/**
 * @fileoverview no-unchecked-numeric-parse — validate parsed numeric strings with Number.isFinite or Number.isNaN before using the result.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-unchecked-numeric-parse";
const MAX_SOURCE_LENGTH = 200_000;
const GLOBAL_PARSERS: ReadonlySet<string> = new Set(["parseInt", "parseFloat", "Number"]);
const NUMBER_PARSERS: ReadonlySet<string> = new Set(["parseInt", "parseFloat"]);
const GLOBAL_VALIDATORS: ReadonlySet<string> = new Set(["isNaN", "isFinite"]);
const NUMBER_VALIDATORS: ReadonlySet<string> = new Set(["isFinite", "isNaN", "isSafeInteger", "isInteger"]);
const SEARCH_PARAM_TYPES: ReadonlySet<string> = new Set(["URLSearchParams", "ReadonlyURLSearchParams"]);
const NUMERIC_STRING_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/iu;

interface Candidate {
  readonly call: ESTree.CallExpression;
  readonly arg: Node;
  readonly searchParamReceiver: Node | null;
  readonly parserName: string;
  readonly isNumberCoercion: boolean;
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

    return {
      before() {
        tsrs = null;
        candidates = [];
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
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.optional) return;
        const source = context.sourceCode;
        const [firstArg] = node.arguments;
        if (
          firstArg === undefined ||
          firstArg.type === "SpreadElement" ||
          !isNumericParser(source, node.callee) ||
          isStaticFiniteNumericString(firstArg) ||
          isProvenNumericInput(firstArg, node, source) ||
          isResultValidated(node, source)
        ) {
          return;
        }
        const parserName = source.getText(node.callee);
        candidates.push({
          call: node,
          arg: firstArg,
          searchParamReceiver: extractSearchParamReceiver(firstArg),
          parserName,
          isNumberCoercion: parserName === "Number",
        });
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const matched = tsrs.run((file) => {
          const native = nativeTypes(file);
          const argTypes = native.file.typesOf(candidates.map((item) => item.arg)) as (Type | undefined)[];
          const spNodes = candidates.flatMap((item, idx) =>
            item.searchParamReceiver === null ? [] : [{ idx, node: item.searchParamReceiver }],
          );
          const spTypes =
            spNodes.length === 0
              ? []
              : (native.file.typesOf(spNodes.map((entry) => entry.node)) as (Type | undefined)[]);
          const ownedBySearchParamRule = new Set<number>();
          for (const [i, entry] of spNodes.entries()) {
            const receiverType = spTypes[i];
            if (receiverType !== undefined && isSearchParamType(receiverType)) {
              ownedBySearchParamRule.add(entry.idx);
            }
          }
          return argTypes.map(
            (type, idx) =>
              !ownedBySearchParamRule.has(idx) &&
              isUnboundedStringType(native, type, candidates[idx]?.isNumberCoercion === true),
          );
        });
        if (matched === null) return;
        for (const [index, candidate] of candidates.entries()) {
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

function isUnshadowedGlobal(source: SourceCode, node: Identifier): boolean {
  const variable = findVariable(source.getScope(node), node.name);
  return variable === null || variable.defs.length === 0;
}

function isStaticFiniteNumericString(node: Node): boolean {
  const evaluated = staticValue(node);
  if (evaluated === null) return false;
  if (typeof evaluated.value === "number") return Number.isFinite(evaluated.value);
  return typeof evaluated.value === "string" && NUMERIC_STRING_RE.test(evaluated.value.trim());
}

function isProvenNumericInput(arg: Node, call: ESTree.CallExpression, source: SourceCode): boolean {
  const unwrapped = unwrapExpression(arg);
  const coreArg =
    unwrapped.type === "LogicalExpression" && (unwrapped.operator === "??" || unwrapped.operator === "||")
      ? unwrapExpression(unwrapped.left)
      : unwrapped;
  return (
    isNumberInputTargetValue(coreArg, call) ||
    isGuardedByNumericRegexTest(source.getText(coreArg), call, source) ||
    isNumericRegexCapture(coreArg, source, 0)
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

function isGuardedByNumericRegexTest(argText: string, call: ESTree.CallExpression, source: SourceCode): boolean {
  let current: Node | null = call;
  while (current !== null) {
    const parent = parentOf(current);
    if (parent === null) break;
    if (
      (parent.type === "IfStatement" && parent.consequent === current && testsNumericRegexOn(parent.test, argText, source)) ||
      (parent.type === "ConditionalExpression" && parent.consequent === current && testsNumericRegexOn(parent.test, argText, source)) ||
      (parent.type === "LogicalExpression" && parent.operator === "&&" && parent.right === current && testsNumericRegexOn(parent.left, argText, source))
    ) {
      return true;
    }
    if (parent.type === "FunctionDeclaration" || parent.type === "FunctionExpression" || parent.type === "ArrowFunctionExpression") {
      break;
    }
    current = parent;
  }
  return false;
}

function testsNumericRegexOn(test: Node, argText: string, source: SourceCode): boolean {
  const expr = unwrapExpression(test);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return testsNumericRegexOn(expr.left, argText, source) || testsNumericRegexOn(expr.right, argText, source);
  }
  if (expr.type !== "CallExpression") return false;
  const [arg, extra] = expr.arguments;
  if (arg === undefined || extra !== undefined || source.getText(unwrapExpression(arg)) !== argText) return false;
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "test") return false;
  const pattern = resolveRegexPattern(callee.object, source);
  return pattern !== null && isNumericRegexPattern(pattern);
}

const MAX_ALIAS_DEPTH = 3;

function isNumericRegexCapture(node: Node, source: SourceCode, depth: number): boolean {
  if (depth > MAX_ALIAS_DEPTH) return false;
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);

  const directPattern = regexPatternFromMatchExpr(expr, source, depth);
  if (directPattern !== null && isNumericRegexPattern(directPattern)) return true;

  if (expr.type === "MemberExpression") {
    const obj = unwrapExpression(expr.object);
    if (isNumericRegexCapture(obj, source, depth + 1)) return true;
  }

  if (expr.type === "Identifier") {
    const init = singleVariableInit(expr, source);
    if (init !== null) return isNumericRegexCapture(init, source, depth + 1);
  }
  return false;
}

function regexPatternFromMatchExpr(node: Node, source: SourceCode, depth: number): string | null {
  if (depth > MAX_ALIAS_DEPTH) return null;
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    if (prop === "groups" || expr.computed) {
      return regexPatternFromMatchExpr(expr.object, source, depth + 1);
    }
    return null;
  }
  if (expr.type === "Identifier") {
    const init = singleVariableInit(expr, source);
    return init === null ? null : regexPatternFromMatchExpr(init, source, depth + 1);
  }
  if (expr.type !== "CallExpression") return null;
  const [arg, extra] = expr.arguments;
  if (arg === undefined || extra !== undefined) return null;
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "MemberExpression") return null;
  switch (getPropertyName(callee)) {
    case "at":
      return regexPatternFromMatchExpr(callee.object, source, depth + 1);
    case "exec":
      return resolveRegexPattern(callee.object, source);
    case "match":
      return resolveRegexPattern(arg, source);
    default:
      return null;
  }
}

function singleVariableInit(id: Identifier, source: SourceCode): Node | null {
  const variable = findVariable(source.getScope(id), id.name);
  const [def, extra] = variable?.defs ?? [];
  if (def === undefined || extra !== undefined || def.type !== "Variable") return null;
  return (def.node as ESTree.VariableDeclarator).init;
}

function resolveRegexPattern(node: Node, source: SourceCode): string | null {
  const expr = unwrapExpression(node);
  if (expr.type === "Literal" && "regex" in expr && expr.regex !== undefined) {
    return (expr.regex as { readonly pattern: string }).pattern;
  }
  if (expr.type === "Identifier") {
    const init = singleVariableInit(expr, source);
    if (init !== null) return resolveRegexPattern(init, source);
  }
  return null;
}

function isNumericRegexPattern(pattern: string): boolean {
  return /\\d|\[0-9\]/u.test(pattern);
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

function isSearchParamType(type: Type): boolean {
  const nonNullable = type.getNonNullableType();
  const symbol = nonNullable.getSymbol() ?? nonNullable.getAliasSymbol();
  return symbol !== undefined && SEARCH_PARAM_TYPES.has(symbol.name);
}

function isUnboundedStringType(native: NativeTypes, type: Type | undefined, strictStringOnly: boolean): boolean {
  if (type === undefined) return false;
  const flags = native.sync.TypeFlags;
  if ((type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  const members = unionMembers(type.getNonNullableType());
  let hasUnboundedString = false;
  for (const member of members) {
    if ((member.flags & (flags.String | flags.TemplateLiteral | flags.StringMapping)) !== 0) {
      hasUnboundedString = true;
      continue;
    }
    if (member.isStringLiteralType()) {
      if (!NUMERIC_STRING_RE.test(member.value.trim())) hasUnboundedString = true;
      continue;
    }
    // For `Number(x)`, skip broad mixed-primitive unions like `string | number | boolean | bigint | RegExp`.
    if (strictStringOnly) return false;
  }
  return hasUnboundedString;
}

function isResultValidated(call: ESTree.CallExpression, source: SourceCode): boolean {
  const subject = outerExpression(call);
  const parent = parentOf(subject);
  if (parent === null) return false;
  if (
    isValidationCallArgument(subject, parent, source) ||
    (parent.type === "LogicalExpression" && parent.operator === "||" && parent.left === subject) ||
    (parent.type === "BinaryExpression" && isNanSafeRelationalTest(parent))
  ) {
    return true;
  }
  const targetIdentifier = assignedIdentifier(subject, parent);
  return targetIdentifier !== null && isVariableValidatedBeforeUse(targetIdentifier, subject.range[1], source);
}

function assignedIdentifier(subject: Node, parent: Node): Identifier | null {
  if (parent.type === "VariableDeclarator" && parent.init === subject && parent.id.type === "Identifier") {
    return parent.id;
  }
  if (parent.type === "AssignmentExpression" && parent.right === subject && parent.left.type === "Identifier") {
    return parent.left;
  }
  if (parent.type === "ConditionalExpression" && (parent.consequent === subject || parent.alternate === subject)) {
    const outer = outerExpression(parent);
    const grandParent = parentOf(outer);
    if (grandParent !== null) return assignedIdentifier(outer, grandParent);
  }
  return null;
}

function isValidationCallArgument(subject: Node, parent: Node, source: SourceCode): boolean {
  if (parent.type !== "CallExpression" || parent.arguments[0] !== subject) return false;
  const callee = unwrapExpression(parent.callee);
  if (callee.type === "Identifier") {
    return GLOBAL_VALIDATORS.has(callee.name) && isUnshadowedGlobal(source, callee);
  }
  if (callee.type !== "MemberExpression" || callee.computed || callee.object.type !== "Identifier") return false;
  return (
    (callee.object.name === "Number" &&
      callee.property.type === "Identifier" &&
      NUMBER_VALIDATORS.has(callee.property.name) &&
      isUnshadowedGlobal(source, callee.object)) ||
    (callee.object.name === "Object" && getPropertyName(callee) === "is" && parent.arguments.length === 2)
  );
}

function isNanSafeRelationalTest(expr: Extract<Node, { type: "BinaryExpression" }>): boolean {
  return (
    expr.operator === ">" ||
    expr.operator === ">=" ||
    expr.operator === "<" ||
    expr.operator === "<=" ||
    expr.operator === "===" ||
    expr.operator === "!=="
  );
}

function isVariableValidatedBeforeUse(
  identifier: Identifier,
  initEnd: number,
  source: SourceCode,
): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return false;
  const reads = variable.references
    .filter((ref) => !ref.isWrite() && ref.identifier.range[0] > initEnd)
    .toSorted((a, b) => a.identifier.range[0] - b.identifier.range[0]);
  if (reads.length === 0) return true;

  for (const read of reads) {
    const id = outerExpression(read.identifier);
    const parent = parentOf(id);
    if (parent === null) continue;
    return isValidatingRead(id, parent, identifier.name, source);
  }
  return false;
}

function isValidatingRead(id: Node, parent: Node, varName: string, source: SourceCode): boolean {
  return (
    isValidationCallArgument(id, parent, source) ||
    (parent.type === "BinaryExpression" &&
      (parent.operator === "!==" || parent.operator === "===") &&
      parent.left.type === "Identifier" &&
      parent.right.type === "Identifier" &&
      parent.left.name === varName &&
      parent.right.name === varName) ||
    (parent.type === "BinaryExpression" && isNanSafeRelationalTest(parent) && isInsideCondition(parent)) ||
    (parent.type === "LogicalExpression" && parent.operator === "||" && parent.left === id)
  );
}

function isInsideCondition(node: Node): boolean {
  let current: Node = node;
  let parent = parentOf(current);
  while (parent !== null) {
    if (
      (parent.type === "IfStatement" && parent.test === current) ||
      (parent.type === "ConditionalExpression" && parent.test === current) ||
      (parent.type === "WhileStatement" && parent.test === current)
    ) {
      return true;
    }
    if (parent.type === "LogicalExpression" || parent.type === "UnaryExpression") {
      current = parent;
      parent = parentOf(current);
      continue;
    }
    return false;
  }
  return false;
}
