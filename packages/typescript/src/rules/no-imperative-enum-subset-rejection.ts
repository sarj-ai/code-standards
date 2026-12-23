/**
 * @fileoverview no-imperative-enum-subset-rejection — narrow finite-union parameter types instead of throwing on unsupported variants at runtime.
 *
 * Parity with Python SARJ698. Inspects leading throw-guard `if` statements on
 * direct function/method parameters (or their immediate properties) whose
 * resolved TypeScript type is already a finite literal union of at least two
 * members. When a guard rejects a proper subset of those variants before
 * subsequent handler logic, callers can pass illegal values that only fail at
 * runtime instead of at compile time.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import type { TsrsFile, TsrsServices, TsrsType, TsrsTypeFlags } from "../utils/tsrs-services.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-imperative-enum-subset-rejection";
const MAX_DISPLAY = 3;

interface RejectionCandidate {
  readonly guard: ESTree.IfStatement;
  readonly target: ESTree.Expression;
  readonly targetLabel: string;
  readonly caseExprs: readonly ESTree.Expression[];
  readonly negated: boolean;
}

interface GuardMatch {
  readonly targetKey: string;
  readonly target: ESTree.Expression;
  readonly cases: readonly ESTree.Expression[];
  readonly negated: boolean;
}

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Narrow finite-union parameter types instead of rejecting unsupported variants at runtime.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      rejectByEquality:
        "Parameter guard on `{{target}}` rejects finite-union variants ({{literals}}) at runtime. Narrow the parameter type with `Exclude` so unsupported variants fail at compile time.",
      rejectByInequality:
        "Parameter guard on `{{target}}` restricts a finite union to ({{literals}}) at runtime. Narrow the parameter type with `Extract` or the supported subset so unsupported variants fail at compile time.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: RejectionCandidate[] = [];

    function visitFunction(node: FunctionNode): void {
      if (node.body?.type !== "BlockStatement" || node.returnType?.typeAnnotation.type === "TSTypePredicate") return;
      const params = parameterNames(node);
      if (params.size === 0) return;

      const body = node.body.body;
      const prefixGuards: ESTree.IfStatement[] = [];
      let index = 0;
      while (index < body.length) {
        const statement = body[index];
        if (statement?.type === "IfStatement" && statement.alternate === null && isUnconditionalThrow(statement.consequent)) {
          prefixGuards.push(statement);
          index += 1;
        } else {
          break;
        }
      }
      // Dedicated single-guard assertion helpers have no subsequent handler logic.
      if (index >= body.length) return;

      for (const guard of prefixGuards) {
        const match = matchGuardTest(guard.test, params);
        if (match === null) continue;
        candidates.push({
          guard,
          target: match.target,
          targetLabel: context.sourceCode.getText(match.target),
          caseExprs: match.cases,
          negated: match.negated,
        });
      }
    }

    return {
      before() {
        candidates = [];
        if (isGeneratedFile(context, context.sourceCode.text) || isTestFile(context)) {
          tsrs = null;
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      FunctionDeclaration: visitFunction,
      FunctionExpression: visitFunction,
      ArrowFunctionExpression: visitFunction,
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const results = tsrs.run((file) => evaluateCandidates(file, candidates));
        if (results === null) return;
        candidates.forEach((candidate, i) => {
          const literals = results[i];
          if (literals === null || literals === undefined) return;
          context.report({
            node: candidate.guard,
            messageId: candidate.negated ? "rejectByInequality" : "rejectByEquality",
            data: { target: candidate.targetLabel, literals },
          });
        });
      },
    };
  },
});

function parameterNames(fn: FunctionNode): ReadonlySet<string> {
  const names = new Set<string>();
  for (const param of fn.params) {
    if (param.type === "Identifier" && param.name === "this") continue;
    // An unannotated callback parameter takes its type from the callee, so this function cannot narrow it.
    if ((param.type === "Identifier" || param.type === "ObjectPattern") && !param.typeAnnotation) continue;
    collectPatternNames(param, names);
  }
  return names;
}

function collectPatternNames(pattern: Node, names: Set<string>): void {
  if (pattern.type === "Identifier") {
    names.add(pattern.name);
    return;
  }
  if (pattern.type === "AssignmentPattern") {
    collectPatternNames(pattern.left, names);
    return;
  }
  if (pattern.type === "TSParameterProperty") {
    collectPatternNames(pattern.parameter, names);
    return;
  }
  if (pattern.type === "ObjectPattern") {
    for (const property of pattern.properties) {
      if (property.type === "Property") collectPatternNames(property.value, names);
    }
  }
}

function isUnconditionalThrow(statement: ESTree.Statement): boolean {
  if (statement.type === "ThrowStatement") return true;
  if (statement.type !== "BlockStatement" || statement.body.length === 0 ||
    statement.body.at(-1)?.type !== "ThrowStatement") return false;
  return statement.body.slice(0, -1).every((part) =>
    part.type === "VariableDeclaration" || part.type === "ExpressionStatement" || part.type === "EmptyStatement");
}

function matchGuardTest(raw: ESTree.Expression, params: ReadonlySet<string>): GuardMatch | null {
  const node = unwrapExpression(raw);
  if (node.type === "LogicalExpression" && (node.operator === "||" || node.operator === "&&")) {
    const left = matchGuardTest(node.left, params);
    const right = matchGuardTest(node.right, params);
    if (left === null || right === null || left.targetKey !== right.targetKey || left.negated !== right.negated) return null;
    // `x === "a" || x === "b"` rejects the union; `x !== "a" && x !== "b"` accepts only the union.
    const expectedNegated = node.operator === "&&";
    if (left.negated !== expectedNegated) return null;
    return { targetKey: left.targetKey, target: left.target, cases: [...left.cases, ...right.cases], negated: left.negated };
  }
  return matchSingleComparison(raw, params);
}

function matchSingleComparison(raw: ESTree.Expression, params: ReadonlySet<string>): GuardMatch | null {
  const node = unwrapExpression(raw);
  if (node.type === "UnaryExpression" && node.operator === "!") {
    return matchIncludesGuard(node.argument, params, true);
  }
  if (node.type === "CallExpression") {
    return matchIncludesGuard(node, params, false);
  }
  if (node.type !== "BinaryExpression" || (node.operator !== "===" && node.operator !== "!==")) return null;
  const negated = node.operator === "!==";
  const leftKey = parameterTargetKey(node.left, params);
  const rightKey = parameterTargetKey(node.right, params);
  if (leftKey !== null && rightKey === null && isCaseExpression(node.right)) {
    return { targetKey: leftKey, target: node.left, cases: [node.right], negated };
  }
  if (rightKey !== null && leftKey === null && isCaseExpression(node.left)) {
    return { targetKey: rightKey, target: node.right, cases: [node.left], negated };
  }
  return null;
}

function matchIncludesGuard(raw: Node, params: ReadonlySet<string>, negated: boolean): GuardMatch | null {
  const node = unwrapExpression(raw);
  if (node.type !== "CallExpression" || node.arguments.length !== 1) return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "includes") return null;
  const list = unwrapExpression(callee.object);
  if (list.type !== "ArrayExpression" || list.elements.length === 0) return null;
  const arg = node.arguments[0];
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const targetKey = parameterTargetKey(arg, params);
  if (targetKey === null) return null;
  const cases: ESTree.Expression[] = [];
  for (const element of list.elements) {
    if (element === null || element.type === "SpreadElement" || !isCaseExpression(element)) return null;
    cases.push(element);
  }
  return { targetKey, target: arg, cases, negated };
}

function parameterTargetKey(raw: Node, params: ReadonlySet<string>): string | null {
  const node = unwrapExpression(raw);
  if (node.type === "Identifier") return params.has(node.name) ? `p:${node.name}` : null;
  if (node.type === "MemberExpression" && !node.optional) {
    const owner = unwrapExpression(node.object);
    if (owner.type !== "Identifier" || !params.has(owner.name)) return null;
    const prop = getPropertyName(node);
    return prop === null ? null : `p:${owner.name}.${prop}`;
  }
  return null;
}

function isCaseExpression(raw: Node): boolean {
  const node = unwrapExpression(raw);
  if (node.type === "Literal") return !("regex" in node && node.regex !== undefined && node.regex !== null) && node.value !== null;
  if (node.type === "TemplateLiteral") return node.expressions.length === 0;
  if (node.type === "UnaryExpression") return (node.operator === "-" || node.operator === "+") && isCaseExpression(node.argument);
  if (node.type === "MemberExpression") return !node.computed && getPropertyName(node) !== null;
  return false;
}

function evaluateCandidates(file: TsrsFile, candidates: readonly RejectionCandidate[]): (string | null)[] {
  const caseFlags = finiteCaseFlags(file.flags);
  const nullishFlags = file.flags.Null | file.flags.Undefined;
  const targetTypes = file.typesOf(candidates.map((item) => item.target));
  const unions = targetTypes.map((type) => type?.isUnionType() === true ? type : undefined);
  const presentUnions = unions.filter((type) => type !== undefined);
  const memberLists = file.batch(presentUnions.map((type) => type.getTypes.gen()));
  let next = 0;
  const literalMembersByCandidate = unions.map((type) => {
    if (type === undefined) return undefined;
    const members = memberLists[next++] ?? [];
    const nonNullish = members.filter((member) => (member.flags & nullishFlags) === 0);
    if (nonNullish.length < 2 || nonNullish.some((member) => (member.flags & caseFlags) === 0)) return undefined;
    return nonNullish;
  });

  const activeCaseExprs = candidates.map((item, i) => literalMembersByCandidate[i] === undefined ? [] : item.caseExprs);
  const caseTypes = file.typesOf(activeCaseExprs.flat());
  const finiteCases = caseTypes.map((type) =>
    type !== undefined && !type.isUnionType() && (type.flags & caseFlags) !== 0 ? type : undefined);

  const allTypes = [...new Set<TsrsType>([
    ...literalMembersByCandidate.flatMap((members) => members ?? []),
    ...finiteCases.filter((type) => type !== undefined),
  ])];
  const printable = allTypes.filter((type) => (type.flags & file.flags.UniqueESSymbol) === 0);
  const printed = printable.length === 0 ? [] : file.batch(printable.map((type) => file.checker.typeToString.gen(type)));
  const nameOf = new Map(printable.map((type, i) => [type, printed[i]]));

  let offset = 0;
  return candidates.map((_candidate, i) => {
    const count = activeCaseExprs[i]?.length ?? 0;
    const compared = finiteCases.slice(offset, offset + count);
    offset += count;
    const members = literalMembersByCandidate[i];
    return members === undefined
      ? null
      : matchedProperSubset(members, compared, nameOf, file.flags.UniqueESSymbol);
  });
}

function matchedProperSubset(
  members: readonly TsrsType[],
  compared: readonly (TsrsType | undefined)[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
  uniqueSymbolFlag: number,
): string | null {
  if (compared.length === 0 || compared.some((type) => type === undefined)) return null;
  const union = indexTypes(members, nameOf, uniqueSymbolFlag);
  if (union === null) return null;

  const matchedIds = new Set<number>();
  const matchedNames = new Set<string>();
  for (const item of compared) {
    if (item === undefined) return null;
    if ((item.flags & uniqueSymbolFlag) !== 0) {
      if (!union.symbolIds.has(item.id)) return null;
      matchedIds.add(item.id);
    } else {
      const name = nameOf.get(item);
      if (name === undefined || !union.names.has(name)) return null;
      matchedNames.add(name);
    }
  }
  const matchedCount = matchedIds.size + matchedNames.size;
  if (matchedCount === 0 || matchedCount >= members.length) return null;
  return formatLiterals([...matchedNames, ...Array.from(matchedIds, () => "symbol")]);
}

function indexTypes(
  members: readonly TsrsType[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
  uniqueSymbolFlag: number,
) {
  const symbolIds = new Set<number>();
  const names = new Set<string>();
  for (const member of members) {
    if ((member.flags & uniqueSymbolFlag) !== 0) symbolIds.add(member.id);
    else {
      const name = nameOf.get(member);
      if (name === undefined) return null;
      names.add(name);
    }
  }
  return { symbolIds, names };
}

function finiteCaseFlags(flags: TsrsTypeFlags): number {
  return flags.StringLiteral | flags.NumberLiteral | flags.EnumLiteral | flags.BigIntLiteral | flags.UniqueESSymbol;
}

function formatLiterals(names: readonly string[]): string {
  const shown = names.slice(0, MAX_DISPLAY);
  const rest = names.length - shown.length;
  return rest > 0 ? `${shown.join(", ")} (and ${String(rest)} more)` : shown.join(", ");
}
