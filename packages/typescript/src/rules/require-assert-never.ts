/**
 * @fileoverview require-assert-never — a switch over a union whose `default` does no runtime work or returns a silent fallback stops being exhaustive the day the union grows.
 *
 * Port of the 18.x `require-assert-never` rule, extended to catch exhaustive
 * switches whose `default` silently returns a fallback without a `never`
 * witness. Typed: without tsrs type services it skips the file.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unconditionallyTerminates } from "../utils/ast.js";
import { nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import type { TsrsFile, TsrsServices, TsrsTypeFlags } from "../utils/tsrs-services.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { emptyAssertionFix } from "./_empty-assertion-fix.js";

const NAME = "require-assert-never";

/** Empty statements and empty blocks are not runtime handling. */
function isRuntimeHandlingStatement(statement: ESTree.Statement): boolean {
  if (statement.type === "EmptyStatement") return false;
  if (statement.type === "BreakStatement") return statement.label !== null;
  if (statement.type === "TSTypeAliasDeclaration" || statement.type === "TSInterfaceDeclaration") return false;
  if (statement.type === "BlockStatement") return statement.body.some(isRuntimeHandlingStatement);
  return true;
}

/** An empty non-final default falls through to a case that handles it. */
function isFallthroughDefault(node: ESTree.SwitchStatement, defaultIndex: number): boolean {
  const defaultCase = node.cases[defaultIndex];
  return defaultCase !== undefined && defaultCase.consequent.length === 0 && defaultIndex < node.cases.length - 1;
}

/** Honor a comment that makes an empty default an intentional no-op. */
function isCommentOnlyNoopDefault(defaultCase: ESTree.SwitchCase, sourceCode: SourceCode): boolean {
  const [only, extra] = defaultCase.consequent;
  if (only === undefined) {
    const defaultToken = sourceCode.getFirstToken(defaultCase);
    const colonToken = defaultToken ? sourceCode.getTokenAfter(defaultToken) : null;
    return colonToken !== null && sourceCode.getCommentsAfter(colonToken).length > 0;
  }
  if (
    extra === undefined && only.type === "BlockStatement" &&
    !only.body.some(isRuntimeHandlingStatement)
  ) {
    return sourceCode.getCommentsInside(only).length > 0;
  }
  return false;
}

/** True when a node already contains a syntactic `never` witness or an explicit `throw`. */
function hasSyntacticNeverOrThrow(node: Node): boolean {
  if (node.type === "ThrowStatement" ||
    (node.type === "TSSatisfiesExpression" && node.typeAnnotation.type === "TSNeverKeyword") ||
    (node.type === "VariableDeclarator" && node.id.type === "Identifier" &&
      node.id.typeAnnotation?.typeAnnotation.type === "TSNeverKeyword")) return true;
  return forEachOwnAstChild(node, hasSyntacticNeverOrThrow);
}

function collectCalls(node: Node, calls: ESTree.CallExpression[]): void {
  if (node.type === "CallExpression") calls.push(node);
  forEachOwnAstChild(node, (child) => {
    collectCalls(child, calls);
  });
}

function unwrapDefaultStatements(defaultCase: ESTree.SwitchCase): readonly ESTree.Statement[] {
  const [outer, second] = defaultCase.consequent;
  if (second !== undefined || outer?.type !== "BlockStatement") return defaultCase.consequent;
  let statements = outer.body;
  while (statements.length === 1 && statements[0]?.type === "BlockStatement" && statements[0].body.length === 1) {
    statements = statements[0].body;
  }
  return statements;
}

interface Candidate {
  readonly kind: "empty" | "silentFallback";
  readonly node: ESTree.SwitchStatement;
  readonly defaultCase: ESTree.SwitchCase;
  readonly returnArg: ESTree.Expression | null;
  readonly calls: readonly ESTree.CallExpression[];
}

function hasTypedNeverWitness(file: TsrsFile, candidate: Candidate): boolean {
  const native = nativeTypes(file);
  const neverFlag = native.sync.TypeFlags.Never;
  if (candidate.returnArg !== null) {
    const returnTs = native.node(candidate.returnArg);
    if (returnTs !== undefined) {
      const [returnType] = native.checker.getTypeAtLocation([returnTs]);
      if (returnType !== undefined && (returnType.flags & neverFlag) !== 0) return true;
    }
  }
  for (const call of candidate.calls) {
    const callTs = native.node(call);
    if (callTs === undefined) continue;
    const signature = native.checker.getResolvedSignature(callTs);
    if (signature === undefined) continue;
    const ret = native.checker.getReturnTypeOfSignature(signature);
    if ((ret.flags & neverFlag) !== 0) return true;
    for (const parameter of signature.getParameters()) {
      const paramType = native.checker.getTypeOfSymbol(parameter);
      if ((paramType.flags & neverFlag) !== 0) return true;
    }
  }
  return false;
}

/** Which candidates have explicit cases covering every finite constituent of the discriminant, in batched requests. */
function exhaustiveSwitches(file: TsrsFile, candidates: readonly Candidate[]): boolean[] {
  const finite = finiteFlags(file.flags);
  const discriminants = file.typesOf(candidates.map(({ node }) => node.discriminant));
  const unions = discriminants.map((type) => type?.isUnionType() === true ? type : undefined);
  const present = unions.filter((type) => type !== undefined);
  const memberLists = file.batch(present.map((type) => type.getTypes.gen()));
  let next = 0;
  const constituents = unions.map((type) => type === undefined ? undefined : memberLists[next++] ?? []);
  // A fully covered boolean switch has no evolving domain for assertNever to
  // guard, so requiring a default assertion would only add ceremony.
  const open = constituents.map((members) => members === undefined || members.length < 2 ||
    members.every((member) => (member.flags & file.flags.BooleanLiteral) !== 0) ||
    members.some((member) => (member.flags & finite) === 0));
  const tests = candidates.map(({ node }, i) => open[i] === true ? [] : node.cases.flatMap((caseNode) => caseNode.test ?? []));
  const testTypes = file.typesOf(tests.flat());
  // A union-valued expression evaluates to one value, not every alternative.
  const finiteTests = testTypes.map((type) => type !== undefined && !type.isUnionType() && (type.flags & finite) !== 0 ? type : undefined);
  const named = [...new Set([
    ...constituents.flatMap((members, i) => open[i] === true ? [] : members ?? []),
    ...finiteTests.filter((type) => type !== undefined),
  ])];
  const printable = named.filter((type) => (type.flags & file.flags.UniqueESSymbol) === 0);
  const names = printable.length === 0 ? [] : file.batch(printable.map((type) => file.checker.typeToString.gen(type)));
  const nameOf = new Map(printable.map((type, i) => [type, names[i]]));
  let offset = 0;
  return candidates.map((candidate, i) => {
    const caseTypes = finiteTests.slice(offset, offset + (tests[i]?.length ?? 0));
    offset += tests[i]?.length ?? 0;
    if (open[i] === true) return false;
    const symbols = new Set(caseTypes.flatMap((type) =>
      type !== undefined && (type.flags & file.flags.UniqueESSymbol) !== 0 ? [type.id] : []));
    const handled = new Set(caseTypes.flatMap((type) => {
      if (type === undefined || (type.flags & file.flags.UniqueESSymbol) !== 0) return [];
      const name = nameOf.get(type);
      return name === undefined ? [] : [name];
    }));
    const allCovered = (constituents[i] ?? []).every((member) => {
      if ((member.flags & file.flags.UniqueESSymbol) !== 0) return symbols.has(member.id);
      const name = nameOf.get(member);
      return name !== undefined && handled.has(name);
    });
    if (!allCovered) return false;
    return candidate.kind === "empty" || !hasTypedNeverWitness(file, candidate);
  });
}

function finiteFlags(flags: TsrsTypeFlags): number {
  return flags.StringLiteral | flags.NumberLiteral | flags.BigIntLiteral | flags.BooleanLiteral | flags.EnumLiteral | flags.UniqueESSymbol |
    flags.Null | flags.Undefined;
}

export default defineRule({
  meta: {
    type: "problem",
    fixable: "code",
    docs: {
      description: "Require a never witness in empty or unreachable fallback switch defaults so discriminated unions remain exhaustive at compile time.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingAssertNever:
        "Empty switch `default` case — add runtime handling or a never witness so the discriminated union is exhaustively checked at compile time.",
      silentFallbackDefault:
        "Switch `default` silently returns a fallback even though every union member is already handled — add an `assertNever` call or `satisfies never` witness so future union members fail at compile time.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    function report(exhaustive: readonly boolean[]): void {
      candidates.forEach(({ kind, node, defaultCase }, i) => {
        if (exhaustive[i] !== true) return;
        if (kind === "silentFallback") {
          context.report({ node: defaultCase, messageId: "silentFallbackDefault" });
          return;
        }
        const fix = emptyAssertionFix(context.sourceCode, node, defaultCase);
        context.report({ node: defaultCase, messageId: "missingAssertNever", ...(fix !== null && { fix }) });
      });
    }

    return {
      before() {
        candidates = [];
        // Exhaustiveness cannot be proven from syntax alone; without types the rule stays silent.
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      SwitchStatement(node) {
        const defaultIndex = node.cases.findIndex((caseNode) => caseNode.test === null);
        if (defaultIndex === -1) return;
        const defaultCase = node.cases[defaultIndex];
        if (defaultCase === undefined) return;
        const previousCase = node.cases[defaultIndex - 1];
        if (previousCase !== undefined && !previousCase.consequent.some(unconditionallyTerminates)) return;
        if (!defaultCase.consequent.some(isRuntimeHandlingStatement)) {
          // A non-final empty default is handled by its following case.
          if (isFallthroughDefault(node, defaultIndex)) return;
          // Comments distinguish deliberate no-ops without requiring type info.
          if (isCommentOnlyNoopDefault(defaultCase, context.sourceCode)) return;
          candidates.push({ kind: "empty", node, defaultCase, returnArg: null, calls: [] });
          return;
        }
        const statements = unwrapDefaultStatements(defaultCase);
        const last = statements.at(-1);
        if (
          last?.type !== "ReturnStatement" || statements.slice(0, -1).some(unconditionallyTerminates) ||
          hasSyntacticNeverOrThrow(defaultCase)
        ) return;
        const calls: ESTree.CallExpression[] = [];
        collectCalls(defaultCase, calls);
        candidates.push({ kind: "silentFallback", node, defaultCase, returnArg: last.argument, calls });
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const exhaustive = tsrs.run((file) => exhaustiveSwitches(file, candidates));
        if (exhaustive === null) return;
        report(exhaustive);
      },
    };
  },
});
