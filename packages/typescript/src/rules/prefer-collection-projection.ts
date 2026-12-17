/** @fileoverview prefer-collection-projection — Build returned collections and simple searches with direct functional operations. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices, type TsrsServices } from "../utils/tsrs-services.js";

interface SearchCandidate {
  readonly node: ESTree.ForOfStatement;
  readonly messageId: "useFind" | "useSome";
  /** The returned match when the loop falls back to `null`, which `.find(...)` cannot tell apart from a matched `undefined`. */
  readonly nullFallbackMatch: Identifier | null;
}

const NAME = "prefer-collection-projection";
const SUMMARY = "Build returned collections and simple searches with direct functional operations.";
const ITERATOR_METHODS: ReadonlySet<string> = new Set(["entries", "keys", "matchAll", "values"]);

function transfersControl(node: Node, source: Readonly<SourceCode>): boolean {
  return (
    node.type === "AwaitExpression" ||
    node.type === "YieldExpression" ||
    forEachAstChild(node, source.visitorKeys, (child) => transfersControl(child, source))
  );
}

function unwrapStatements(body: ESTree.Statement): readonly ESTree.Statement[] {
  return body.type === "BlockStatement" ? body.body : [body];
}

function isNonArrayIterable(node: Node, source: Readonly<SourceCode>): boolean {
  const value = unwrapExpression(node);
  if (value.type === "CallExpression") {
    const callee = unwrapExpression(value.callee);
    if (callee.type === "MemberExpression") {
      const method = getPropertyName(callee);
      if (method !== null && ITERATOR_METHODS.has(method)) return true;
    }
  }
  if (value.type === "NewExpression") {
    const callee = unwrapExpression(value.callee);
    if (callee.type === "Identifier" && (callee.name === "Set" || callee.name === "Map")) return true;
  }
  if (value.type === "Identifier") {
    const local = stableConstInitializer(source, value);
    if (local !== null) return isNonArrayIterable(local.value, source);
  }
  return false;
}

function areArrays(file: TsrsFile, nodes: readonly Node[]): boolean[] {
  const types = file.typesOf(nodes);
  const present = types.filter((type) => type !== undefined);
  const arrays = file.batch(present.map((type) => file.checker.isArrayType.gen(type)));
  let next = 0;
  return types.map((type) => type !== undefined && arrays[next++] === true);
}

function admitUndefined(file: TsrsFile, nodes: readonly Node[]): boolean[] {
  const types = file.typesOf(nodes);
  const unions = types.flatMap((type) => (type?.isUnionType() === true ? [type] : []));
  const members = file.batch(unions.map((type) => type.getTypes.gen()));
  const { flags } = file;
  const open = flags.Any | flags.Unknown | flags.Undefined | flags.Void | flags.TypeParameter | flags.IndexedAccess |
    flags.Conditional | flags.Substitution;
  let next = 0;
  return types.map((type) => {
    if (type === undefined) return true;
    const parts = type.isUnionType() ? (members[next++] ?? [type]) : [type];
    return parts.some((part) => (part.flags & open) !== 0);
  });
}

function checkFirstMatchLoop(
  node: ESTree.ForOfStatement,
  after: ESTree.Statement | undefined,
  source: Readonly<SourceCode>,
): Identifier | null {
  if (
    node.await ||
    node.left.type !== "VariableDeclaration" ||
    node.left.kind !== "const" ||
    node.left.declarations.length !== 1 ||
    node.left.declarations[0]?.id.type !== "Identifier" ||
    isNonArrayIterable(node.right, source) ||
    !isNullishReturn(after, source)
  ) {
    return null;
  }
  const statements = unwrapStatements(node.body);
  if (statements.length !== 1 || statements[0]?.type !== "IfStatement" || statements[0].alternate !== null) return null;
  const consequent = unwrapStatements(statements[0].consequent);
  if (consequent.length !== 1 || consequent[0]?.type !== "ReturnStatement" || consequent[0].argument?.type !== "Identifier") {
    return null;
  }
  const loopVar = node.left.declarations[0].id;
  const returned = consequent[0].argument;
  const loopBinding = findVariable(source.getScope(loopVar), loopVar.name);
  return loopBinding !== null &&
    findVariable(source.getScope(returned), returned.name) === loopBinding &&
    !transfersControl(node.body, source)
    ? returned
    : null;
}

function isNullReturn(statement: ESTree.Statement | undefined): boolean {
  if (statement?.type !== "ReturnStatement" || statement.argument === null) return false;
  const value = unwrapExpression(statement.argument);
  return value.type === "Literal" && value.value === null;
}

function isNullishReturn(statement: ESTree.Statement | undefined, source: Readonly<SourceCode>): boolean {
  if (statement?.type !== "ReturnStatement") return false;
  if (statement.argument === null || isNullReturn(statement)) return true;
  const value = unwrapExpression(statement.argument);
  return (
    value.type === "Identifier" &&
    value.name === "undefined" &&
    (findVariable(source.getScope(value), "undefined")?.defs.length ?? 0) === 0
  );
}

function checkBooleanSearchLoop(
  node: ESTree.ForOfStatement,
  before: ESTree.Statement | undefined,
  source: Readonly<SourceCode>,
): boolean {
  if (
    node.await ||
    node.left.type !== "VariableDeclaration" ||
    node.left.kind !== "const" ||
    isNonArrayIterable(node.right, source) ||
    before?.type !== "VariableDeclaration" ||
    before.kind !== "let" ||
    before.declarations.length !== 1
  ) {
    return false;
  }
  const declaration = before.declarations[0];
  if (
    declaration?.id.type !== "Identifier" ||
    declaration.init?.type !== "Literal" ||
    declaration.init.value !== false
  ) {
    return false;
  }
  const statements = unwrapStatements(node.body);
  if (statements.length !== 1 || statements[0]?.type !== "IfStatement" || statements[0].alternate !== null) return false;
  const consequent = unwrapStatements(statements[0].consequent);
  if (consequent.length !== 2) return false;
  const [assignStmt, breakStmt] = consequent;
  if (
    assignStmt?.type !== "ExpressionStatement" ||
    assignStmt.expression.type !== "AssignmentExpression" ||
    assignStmt.expression.operator !== "=" ||
    assignStmt.expression.left.type !== "Identifier" ||
    assignStmt.expression.right.type !== "Literal" ||
    assignStmt.expression.right.value !== true ||
    breakStmt?.type !== "BreakStatement" ||
    breakStmt.label !== null
  ) {
    return false;
  }
  const target = assignStmt.expression.left;
  const binding = findVariable(source.getScope(declaration.id), declaration.id.name);
  if (
    binding?.defs.length !== 1 ||
    binding.defs[0]?.node !== declaration ||
    findVariable(source.getScope(target), target.name) !== binding
  ) {
    return false;
  }
  const cleanRefs = binding.references.every((reference) => {
    if (reference.init === true || reference.identifier === target) return true;
    if (reference.isWrite()) return false;
    return reference.identifier.range[0] >= node.range[1];
  });
  return cleanRefs && !transfersControl(node.body, source);
}

function checkBuilderLoop(
  node: ESTree.ForOfStatement,
  before: ESTree.Statement | undefined,
  after: ESTree.Statement | undefined,
  source: Readonly<SourceCode>,
): "useProjection" | "useFromEntries" | "useMapConstructor" | null {
  if (
    before?.type !== "VariableDeclaration" ||
    before.kind !== "const" ||
    before.declarations.length !== 1 ||
    after?.type !== "ReturnStatement" ||
    after.argument?.type !== "Identifier"
  ) {
    return null;
  }
  const declaration = before.declarations[0];
  if (declaration?.id.type !== "Identifier" || declaration.init === null) return null;
  const action = singleLoopStatement(node);
  if (action?.type !== "ExpressionStatement") return null;
  const expr = action.expression;

  if (
    declaration.init.type === "ArrayExpression" &&
    declaration.init.elements.length === 0 &&
    expr.type === "CallExpression" &&
    !expr.optional &&
    expr.arguments.length === 1 &&
    expr.arguments[0]?.type !== "SpreadElement" &&
    expr.callee.type === "MemberExpression" &&
    !expr.callee.optional &&
    getPropertyName(expr.callee) === "push" &&
    expr.callee.object.type === "Identifier" &&
    hasOnlyThreeReferences(source, declaration, expr.callee.object, after.argument) &&
    !transfersControl(node.body, source)
  ) {
    return "useProjection";
  }

  if (
    declaration.init.type === "ObjectExpression" &&
    declaration.init.properties.length === 0 &&
    isObjectEntriesCall(node.right, source) &&
    expr.type === "AssignmentExpression" &&
    expr.operator === "=" &&
    expr.left.type === "MemberExpression" &&
    expr.left.computed &&
    !expr.left.optional &&
    expr.left.object.type === "Identifier" &&
    hasOnlyThreeReferences(source, declaration, expr.left.object, after.argument) &&
    !transfersControl(node.body, source)
  ) {
    return "useFromEntries";
  }

  if (
    isGlobalEmptyMap(declaration.init, source) &&
    expr.type === "CallExpression" &&
    !expr.optional &&
    expr.arguments.length === 2 &&
    expr.arguments.every((argument) => argument.type !== "SpreadElement") &&
    expr.callee.type === "MemberExpression" &&
    !expr.callee.optional &&
    getPropertyName(expr.callee) === "set" &&
    expr.callee.object.type === "Identifier" &&
    hasOnlyThreeReferences(source, declaration, expr.callee.object, after.argument) &&
    !transfersControl(node.body, source)
  ) {
    return "useMapConstructor";
  }

  return null;
}

function singleLoopStatement(loop: ESTree.ForOfStatement): ESTree.Statement | null {
  if (loop.await || loop.left.type !== "VariableDeclaration" || loop.left.kind !== "const") return null;
  const statements = unwrapStatements(loop.body);
  if (statements.length === 2) {
    return isContinueGuard(statements[0]) ? statements[1] ?? null : null;
  }
  const [only, extra] = statements;
  return only !== undefined && extra === undefined ? only : null;
}

function isContinueGuard(statement: ESTree.Statement | undefined): boolean {
  if (statement?.type !== "IfStatement" || statement.alternate !== null) return false;
  const body = unwrapStatements(statement.consequent);
  return body.length === 1 && body[0]?.type === "ContinueStatement" && body[0].label === null;
}

function isObjectEntriesCall(node: Node, source: Readonly<SourceCode>): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "CallExpression" || value.optional || value.arguments.length !== 1) return false;
  const callee = unwrapExpression(value.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "entries") return false;
  const receiver = unwrapExpression(callee.object);
  return (
    receiver.type === "Identifier" &&
    receiver.name === "Object" &&
    (findVariable(source.getScope(receiver), "Object")?.defs.length ?? 0) === 0
  );
}

function isGlobalEmptyMap(node: Node, source: Readonly<SourceCode>): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "NewExpression" || value.arguments.length !== 0) return false;
  const callee = unwrapExpression(value.callee);
  return (
    callee.type === "Identifier" &&
    callee.name === "Map" &&
    (findVariable(source.getScope(callee), "Map")?.defs.length ?? 0) === 0
  );
}

function hasOnlyThreeReferences(
  source: Readonly<SourceCode>,
  declaration: ESTree.VariableDeclarator,
  receiver: Identifier,
  returned: Identifier,
): boolean {
  if (declaration.id.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(declaration.id), declaration.id.name);
  return (
    binding?.defs.length === 1 &&
    binding.defs[0]?.node === declaration &&
    findVariable(source.getScope(receiver), receiver.name) === binding &&
    findVariable(source.getScope(returned), returned.name) === binding &&
    binding.references.every(
      (reference) => reference.init === true || reference.identifier === receiver || reference.identifier === returned,
    )
  );
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      useProjection: "Build the array from this iterable with a direct projection. Preserve the order and filter.",
      useFromEntries: "Build this object from entries with `Object.fromEntries(...)` instead of mutating an empty object in a loop.",
      useMapConstructor: "Build this Map directly with `new Map(...)` instead of calling `.set()` in a loop.",
      useFind: "Replace this single-purpose first-match search loop with `.find(...)`.",
      useSome: "Replace this single-purpose boolean search loop with `.some(...)`.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let searchCandidates: SearchCandidate[] = [];

    return {
      before() {
        searchCandidates = [];
        const path = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(path) || isGeneratedFile(path, context.sourceCode.text)) return false;
        tsrs = tsrsServices(context);
        return undefined;
      },
      ForOfStatement(node) {
        const owner = parentOf(node);
        if (owner?.type !== "BlockStatement") return;
        const index = owner.body.indexOf(node);
        const before = owner.body[index - 1];
        const after = owner.body[index + 1];
        const source = context.sourceCode;

        const builderKind = checkBuilderLoop(node, before, after, source);
        if (builderKind !== null) {
          context.report({ node, messageId: builderKind });
          return;
        }
        const match = checkFirstMatchLoop(node, after, source);
        if (match !== null) {
          if (tsrs === null) context.report({ node, messageId: "useFind" });
          else searchCandidates.push({ node, messageId: "useFind", nullFallbackMatch: isNullReturn(after) ? match : null });
          return;
        }
        if (checkBooleanSearchLoop(node, before, source)) {
          if (tsrs === null) context.report({ node, messageId: "useSome" });
          else searchCandidates.push({ node, messageId: "useSome", nullFallbackMatch: null });
        }
      },
      "Program:exit"() {
        if (tsrs === null || searchCandidates.length === 0) return;
        const matches = searchCandidates.flatMap((candidate) => candidate.nullFallbackMatch ?? []);
        const typed = tsrs.run((file) => ({
          arrays: areArrays(file, searchCandidates.map((candidate) => candidate.node.right)),
          ambiguous: admitUndefined(file, matches),
        }));
        if (typed === null) return;
        let next = 0;
        for (const [index, candidate] of searchCandidates.entries()) {
          const ambiguous = candidate.nullFallbackMatch !== null && typed.ambiguous[next++] === true;
          if (typed.arrays[index] === true && !ambiguous) context.report({ node: candidate.node, messageId: candidate.messageId });
        }
      },
    };
  },
});
