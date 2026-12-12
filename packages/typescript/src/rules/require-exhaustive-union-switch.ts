/**
 * @fileoverview require-exhaustive-union-switch — Require finite union switches to handle exhaustiveness with a never witness instead of omitting default or using an undocumented fallback.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import type { TsrsFile, TsrsServices, TsrsTypeFlags } from "../utils/tsrs-services.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "require-exhaustive-union-switch";
const DESCRIPTION =
  "Require finite union switches to handle exhaustiveness with a never witness instead of omitting default or using an undocumented fallback.";
const NEVER_HELPER_PATTERN = /(?:assertNever|exhaustive|unreachable)/iu;

interface MissingDefaultCandidate {
  readonly kind: "missingDefault";
  readonly node: ESTree.SwitchStatement;
}

interface SilentFallbackCandidate {
  readonly kind: "silentFallbackDefault";
  readonly node: ESTree.SwitchStatement;
  readonly defaultCase: ESTree.SwitchCase;
}

type Candidate = MissingDefaultCandidate | SilentFallbackCandidate;

function isRuntimeHandlingStatement(statement: ESTree.Statement): boolean {
  if (statement.type === "EmptyStatement") return false;
  if (statement.type === "BreakStatement") return statement.label !== null;
  if (statement.type === "TSTypeAliasDeclaration" || statement.type === "TSInterfaceDeclaration") return false;
  if (statement.type === "BlockStatement") return statement.body.some(isRuntimeHandlingStatement);
  return true;
}

function isFallthroughDefault(node: ESTree.SwitchStatement, defaultIndex: number): boolean {
  const defaultCase = node.cases[defaultIndex];
  return defaultCase !== undefined && defaultCase.consequent.length === 0 && defaultIndex < node.cases.length - 1;
}

function isNeverWitnessExpression(expr: Node | null | undefined): boolean {
  if (expr === null || expr === undefined) return false;
  if (expr.type === "ParenthesizedExpression") return isNeverWitnessExpression(expr.expression);
  if (expr.type === "TSSatisfiesExpression" && expr.typeAnnotation.type === "TSNeverKeyword") return true;
  if (expr.type === "UnaryExpression" && expr.operator === "void") return isNeverWitnessExpression(expr.argument);
  const value = unwrapExpression(expr);
  if (value.type === "CallExpression") {
    const callee = unwrapExpression(value.callee);
    if (callee.type === "Identifier" && NEVER_HELPER_PATTERN.test(callee.name)) return true;
    if (callee.type === "MemberExpression") {
      const prop = getPropertyName(callee);
      if (prop !== null && NEVER_HELPER_PATTERN.test(prop)) return true;
    }
  }
  return false;
}

function statementHasNeverWitness(statement: ESTree.Statement): boolean {
  switch (statement.type) {
    case "ThrowStatement":
      return true;
    case "ExpressionStatement":
      return isNeverWitnessExpression(statement.expression);
    case "ReturnStatement":
      return isNeverWitnessExpression(statement.argument);
    case "VariableDeclaration":
      return statement.declarations.some(
        (decl) =>
          (decl.id.type === "Identifier" && decl.id.typeAnnotation?.typeAnnotation.type === "TSNeverKeyword") ||
          isNeverWitnessExpression(decl.init),
      );
    case "BlockStatement":
      return statement.body.some(statementHasNeverWitness);
    default:
      return false;
  }
}

function hasTrailingNeverWitness(node: ESTree.SwitchStatement): boolean {
  const parent = parentOf(node);
  if (parent === null) return false;
  const statements =
    parent.type === "BlockStatement" || parent.type === "Program"
      ? parent.body
      : parent.type === "SwitchCase"
        ? parent.consequent
        : null;
  if (statements === null) return false;
  const index = statements.indexOf(node);
  const next = index === -1 ? undefined : statements[index + 1];
  return next !== undefined && statementHasNeverWitness(next);
}

function hasDocumentedFallbackComment(defaultCase: ESTree.SwitchCase, sourceCode: SourceCode): boolean {
  if (sourceCode.getCommentsBefore(defaultCase).length > 0 || sourceCode.getCommentsInside(defaultCase).length > 0) {
    return true;
  }
  const defaultToken = sourceCode.getFirstToken(defaultCase);
  const colonToken = defaultToken ? sourceCode.getTokenAfter(defaultToken) : null;
  return colonToken !== null && sourceCode.getCommentsAfter(colonToken).length > 0;
}

function evaluateCandidates(file: TsrsFile, candidates: readonly Candidate[]): boolean[] {
  const finite = finiteFlags(file.flags);
  const discriminants = file.typesOf(candidates.map(({ node }) => node.discriminant));
  const unions = discriminants.map((type) => (type?.isUnionType() === true ? type : undefined));
  const present = unions.filter((type) => type !== undefined);
  const memberLists = file.batch(present.map((type) => type.getTypes.gen()));
  let next = 0;
  const constituents = unions.map((type) => (type === undefined ? undefined : memberLists[next++] ?? []));
  const isFiniteUnion = constituents.map(
    (members) =>
      members !== undefined &&
      members.length >= 2 &&
      !members.every((member) => (member.flags & file.flags.BooleanLiteral) !== 0) &&
      members.every((member) => (member.flags & finite) !== 0),
  );

  const tests = candidates.map((candidate, i) =>
    isFiniteUnion[i] === true ? candidate.node.cases.flatMap((caseNode) => caseNode.test ?? []) : [],
  );
  const testTypes = file.typesOf(tests.flat());
  const finiteTests = testTypes.map((type) =>
    type !== undefined && !type.isUnionType() && (type.flags & finite) !== 0 ? type : undefined,
  );

  const named = [
    ...new Set([
      ...constituents.flatMap((members, i) => (isFiniteUnion[i] === true ? members ?? [] : [])),
      ...finiteTests.filter((type) => type !== undefined),
    ]),
  ];
  const printable = named.filter((type) => (type.flags & file.flags.UniqueESSymbol) === 0);
  const names = printable.length === 0 ? [] : file.batch(printable.map((type) => file.checker.typeToString.gen(type)));
  const nameOf = new Map(printable.map((type, i) => [type, names[i]]));

  let offset = 0;
  return candidates.map((_candidate, i) => {
    const count = tests[i]?.length ?? 0;
    const caseTypes = finiteTests.slice(offset, offset + count);
    offset += count;
    if (isFiniteUnion[i] !== true) return false;
    const symbols = new Set(
      caseTypes.flatMap((type) =>
        type !== undefined && (type.flags & file.flags.UniqueESSymbol) !== 0 ? [type.id] : [],
      ),
    );
    const handled = new Set(
      caseTypes.flatMap((type) => {
        if (type === undefined || (type.flags & file.flags.UniqueESSymbol) !== 0) return [];
        const name = nameOf.get(type);
        return name === undefined ? [] : [name];
      }),
    );
    return (constituents[i] ?? []).every((member) => {
      if ((member.flags & file.flags.UniqueESSymbol) !== 0) return symbols.has(member.id);
      const name = nameOf.get(member);
      return name !== undefined && handled.has(name);
    });
  });
}

function finiteFlags(flags: TsrsTypeFlags): number {
  return (
    flags.StringLiteral |
    flags.NumberLiteral |
    flags.BooleanLiteral |
    flags.EnumLiteral |
    flags.UniqueESSymbol |
    flags.Null |
    flags.Undefined
  );
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      missingDefault:
        "Finite union `switch` omits a `default` branch; add `default: assertNever(...)` so new union members fail at compile time and unexpected runtime values fail loudly.",
      silentFallbackDefault:
        "Exhaustive finite union `switch` uses an undocumented fallback `default`; replace it with `assertNever(...)` or add a comment explaining the intentional fallback.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    return {
      before() {
        candidates = [];
        if (isTestFile(context) || isGeneratedFile(context, context.sourceCode.text)) return false;
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      SwitchStatement(node) {
        const defaultIndex = node.cases.findIndex((caseNode) => caseNode.test === null);
        if (defaultIndex === -1) {
          if (!hasTrailingNeverWitness(node)) candidates.push({ kind: "missingDefault", node });
          return;
        }
        const defaultCase = node.cases[defaultIndex];
        if (
          defaultCase === undefined ||
          !defaultCase.consequent.some(isRuntimeHandlingStatement) ||
          isFallthroughDefault(node, defaultIndex) ||
          defaultCase.consequent.some(statementHasNeverWitness) ||
          hasDocumentedFallbackComment(defaultCase, context.sourceCode)
        ) {
          return;
        }
        candidates.push({ kind: "silentFallbackDefault", node, defaultCase });
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const hits = tsrs.run((file) => evaluateCandidates(file, candidates));
        if (hits === null) return;
        candidates.forEach((candidate, i) => {
          if (hits[i] !== true) return;
          if (candidate.kind === "missingDefault") {
            context.report({ node: candidate.node, messageId: "missingDefault" });
          } else {
            context.report({ node: candidate.defaultCase, messageId: "silentFallbackDefault" });
          }
        });
      },
    };
  },
});
