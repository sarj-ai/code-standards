/** @fileoverview prefer-collection-projection — Build returned collections and simple searches with direct functional operations. */

import type { Comment, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type Scope, type SourceCode, tsReference } from "../types.js";
import { forEachAstChild, forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices, type TsrsServices } from "../utils/tsrs-services.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";

const NAME = "prefer-collection-projection";
const SUMMARY = "Build returned collections and simple searches with direct functional operations.";
const ITERATOR_METHODS: ReadonlySet<string> = new Set(["entries", "keys", "matchAll", "values"]);
const ASI_HAZARD_STARTS: ReadonlySet<string> = new Set(["(", "[", "`", "/", "+", "-"]);
const GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["globalThis", "global", "window", "self"]);
const SAFE_ARRAY_METHODS: ReadonlySet<string> = new Set(["from", "isArray", "of"]);
const FILE_HAS_WITH = new WeakMap<Node, boolean>();
const FILE_ARRAY_MUTATED = new WeakMap<ESTree.Program, boolean>();

interface ProjectionFixParts {
  readonly loopParam: ESTree.VariableDeclarator["id"];
  readonly pushed: ESTree.Expression;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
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
    let comments: readonly Comment[] | null = null;
    let searchCandidates: { readonly node: ESTree.ForOfStatement; readonly messageId: "useFind" | "useSome" }[] = [];

    return {
      before() {
        tsrs = null;
        comments = null;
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
          comments ??= source.getAllComments();
          const fix =
            builderKind === "useProjection" && before !== undefined && after !== undefined && !hasAnyType(node.right, tsrs)
              ? buildProjectionFix(node, before, after, source, comments)
              : null;
          context.report({ node, messageId: builderKind, ...(fix !== null && { fix }) });
          return;
        }
        if (checkFirstMatchLoop(node, after, source)) {
          if (tsrs === null) context.report({ node, messageId: "useFind" });
          else searchCandidates.push({ node, messageId: "useFind" });
          return;
        }
        if (checkBooleanSearchLoop(node, before, source)) {
          if (tsrs === null) context.report({ node, messageId: "useSome" });
          else searchCandidates.push({ node, messageId: "useSome" });
        }
      },
      "Program:exit"() {
        if (tsrs === null || searchCandidates.length === 0) return;
        const arrays = tsrs.run((file) => areArrays(file, searchCandidates.map((candidate) => candidate.node.right)));
        if (arrays === null) return;
        for (const [index, candidate] of searchCandidates.entries()) {
          if (arrays[index] === true) context.report({ node: candidate.node, messageId: candidate.messageId });
        }
      },
    };
  },
});

function buildProjectionFix(
  node: ESTree.ForOfStatement,
  before: ESTree.Statement,
  after: ESTree.Statement,
  source: SourceCode,
  comments: readonly Comment[],
): ((fixer: Fixer) => ReturnType<Fixer["replaceTextRange"]>) | null {
  const parts = extractProjectionFixParts(node, before, source);
  if (
    parts === null ||
    hasCommentInSpan(comments, before.range[0], after.range[1]) ||
    hasIdentifierNamed(source, "eval") ||
    hasUncheckedElement(node.right, source) ||
    losesNarrowing(parts.pushed, node, before, source) ||
    hasWithStatement(source) ||
    isArrayShadowed(source, before) ||
    isArrayRuntimeMutated(source)
  ) {
    return null;
  }
  const iterText = source.getText(node.right);
  const formattedIter = node.right.type === "SequenceExpression" ? `(${iterText})` : iterText;
  const paramText = source.getText(parts.loopParam);
  const rawBody = source.getText(parts.pushed);
  const formattedBody = needsArrowBodyParens(parts.pushed, rawBody) ? `(${rawBody})` : rawBody;
  const semicolon = needsSemicolon(after, source) ? ";" : "";
  const replacement = `return Array.from(${formattedIter}, (${paramText}) => ${formattedBody})${semicolon}`;
  return (fixer: Fixer) => fixer.replaceTextRange([before.range[0], after.range[1]], replacement);
}

function extractProjectionFixParts(
  node: ESTree.ForOfStatement,
  before: ESTree.Statement,
  source: Readonly<SourceCode>,
): ProjectionFixParts | null {
  if (before.type !== "VariableDeclaration") return null;
  const [declaration, extraDecl] = before.declarations;
  if (extraDecl !== undefined || declaration?.id.type !== "Identifier" || declaration.id.typeAnnotation != null) {
    return null;
  }
  const [only, extraBody] = unwrapStatements(node.body);
  if (extraBody !== undefined || only?.type !== "ExpressionStatement" || only.expression.type !== "CallExpression") {
    return null;
  }
  const [pushed] = only.expression.arguments;
  if (pushed === undefined || pushed.type === "SpreadElement" || node.left.type !== "VariableDeclaration") {
    return null;
  }
  const [loopDecl, extraLoopDecl] = node.left.declarations;
  if (
    extraLoopDecl !== undefined ||
    loopDecl === undefined ||
    loopDecl.init !== null ||
    loopDecl.id.typeAnnotation != null ||
    transfersControl(node.left, source)
  ) {
    return null;
  }
  return { loopParam: loopDecl.id, pushed };
}

/** With type information, an `any` that arrives through a call or a property is visible too. */
function hasAnyType(iterable: Node, tsrs: TsrsServices | null): boolean {
  return tsrs?.run((file) => file.typesOf([iterable]).some((type) => type !== undefined && (type.flags & nativeTypes(file).sync.TypeFlags.Any) !== 0)) ?? false;
}

/** `path.join(…)` and `Math.round(…)`: a plain call needs no check, so only another mention can narrow the function. */
function isModuleCall(member: ESTree.MemberExpression, source: SourceCode): boolean {
  const call = parentOf(member);
  if (call?.type !== "CallExpression" || call.optional || member.optional || call.callee !== member || member.object.type !== "Identifier") return false;
  const definition = findVariable(source.getScope(member.object), member.object.name)?.defs[0];
  return definition === undefined || (definition.type as string) === "ImportBinding";
}

/** `Array.from` infers nothing from `any`, and no overload takes a union of two collections. */
function hasUncheckedElement(iterable: ESTree.Expression, source: SourceCode): boolean {
  if (iterable.type === "TSAsExpression") return iterable.typeAnnotation.type === "TSAnyKeyword";
  const value = unwrapExpression(iterable);
  if (value.type === "CallExpression") return source.getText(value.callee) === "JSON.parse";
  if (value.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(value), value.name)?.identifiers[0];
  const annotation = binding?.type === "Identifier" ? binding.typeAnnotation?.typeAnnotation : undefined;
  return annotation?.type === "TSAnyKeyword" || (annotation?.type === "TSUnionType" &&
    annotation.types.filter((type) => type.type !== "TSNullKeyword" && type.type !== "TSUndefinedKeyword").length > 1);
}

/** TypeScript forgets inside a callback what a check proved about a property, or about a variable that is written later. */
function losesNarrowing(pushed: ESTree.Expression, loop: ESTree.ForOfStatement, before: ESTree.Statement, source: SourceCode): boolean {
  const owner = enclosingFunction(before);
  if (owner === null) return true;
  const paths = new Set<string>();
  const called = new Set<string>();
  const collect = (node: Node): boolean => {
    if (node.type === "MemberExpression") {
      if (isModuleCall(node, source)) called.add(accessPath(node, source));
      else if (!isLoopValue(node, loop, source)) paths.add(accessPath(node, source));
    } else if (node.type === "Identifier" && isWrittenElsewhere(node, owner, before, source)) return true;
    return forEachAstChild(node, source.visitorKeys, collect);
  };
  if (collect(pushed)) return true;
  if (paths.size === 0 && called.size === 0) return false;
  const mentionsPath = (node: Node): boolean => node.range[0] < before.range[0] &&
    ((node.type === "MemberExpression" && narrowable(node)) || forEachAstChild(node, source.visitorKeys, mentionsPath));
  const narrowable = (node: ESTree.MemberExpression): boolean => {
    const path = accessPath(node, source);
    return paths.has(path) || (called.has(path) && !isModuleCall(node, source));
  };
  return mentionsPath(owner);
}

function isLoopValue(member: ESTree.MemberExpression, loop: ESTree.ForOfStatement, source: SourceCode): boolean {
  let root: Node = member;
  while (root.type === "MemberExpression") root = unwrapExpression(root.object);
  if (root.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(root), root.name)?.identifiers[0];
  return binding !== undefined && binding.range[0] >= loop.range[0] && binding.range[1] <= loop.range[1];
}

function isWrittenElsewhere(identifier: Identifier, owner: Node, before: ESTree.Statement, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable?.references.some((reference) => reference.init !== true && reference.isWrite() &&
    (reference.identifier.range[0] > before.range[0] || enclosingFunction(reference.identifier) !== owner)) ?? false;
}

/** One spelling for `a.b`, `a?.b`, `a!.b` and `a["b"]`. */
function accessPath(member: ESTree.MemberExpression, source: SourceCode): string {
  const object = unwrapExpression(member.object);
  const base = object.type === "MemberExpression" ? accessPath(object, source) : source.getText(object);
  const key = member.property.type === "PrivateIdentifier" ? source.getText(member.property) : getPropertyName(member);
  return key === null ? `${base}[${source.getText(member.property)}]` : `${base}.${key}`;
}

function hasCommentInSpan(comments: readonly Comment[], start: number, end: number): boolean {
  return comments.some((comment) => comment.range[0] < end && comment.range[1] > start);
}

function hasWithStatement(source: Readonly<SourceCode>): boolean {
  if (!source.text.includes("with")) return false;
  const root = source.ast;
  const cached = FILE_HAS_WITH.get(root);
  if (cached !== undefined) return cached;
  let found = false;
  const pending: Node[] = [root];
  const seen = new WeakSet<Node>();
  while (pending.length > 0 && !found) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (current.type === "WithStatement") {
      found = true;
      break;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  FILE_HAS_WITH.set(root, found);
  return found;
}

function isArrayShadowed(source: Readonly<SourceCode>, anchor: Node): boolean {
  let scope: Scope | null = source.getScope(anchor);
  while (scope !== null) {
    const variable = scope.set.get("Array");
    if (
      variable?.defs.some(
        (definition) =>
          (definition.type as string) !== "Type" &&
          ((definition.type as string) !== "TSModuleName" ||
            !isTypeOnlyNamespace(definition.node as ESTree.TSModuleDeclaration)),
      ) === true
    ) {
      return true;
    }
    scope = scope.upper;
  }
  return false;
}

function isTypeOnlyNamespace(declaration: ESTree.TSModuleDeclaration): boolean {
  const pending = [declaration];
  while (pending.length > 0) {
    const current = pending.pop();
    if (current?.body === undefined || current.body === null) return false;
    for (const statement of current.body.body) {
      const inner = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
      if (inner == null) return false;
      if (inner.type === "TSInterfaceDeclaration" || inner.type === "TSTypeAliasDeclaration") continue;
      if (inner.type !== "TSModuleDeclaration") return false;
      pending.push(inner as ESTree.TSModuleDeclaration);
    }
  }
  return true;
}

function isArrayRuntimeMutated(source: Readonly<SourceCode>): boolean {
  const cached = FILE_ARRAY_MUTATED.get(source.ast);
  if (cached !== undefined) return cached;
  const mutated =
    hasConstructorAccess(source) ||
    source.scopeManager.scopes.some((scope) =>
      scope.references.some((raw) => {
        const reference = tsReference(raw);
        if (reference.isValueReference === false || typeOnlyReference(reference)) return false;
        return isUnsafeGlobalReference(reference.identifier, source);
      }),
    );
  FILE_ARRAY_MUTATED.set(source.ast, mutated);
  return mutated;
}

function hasConstructorAccess(source: Readonly<SourceCode>): boolean {
  let found = false;
  const pending: Node[] = [source.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0 && !found) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (
      (current.type === "MemberExpression" && staticPropertyName(current, source) === "constructor") ||
      (current.type === "Property" &&
        parentOf(current)?.type === "ObjectPattern" &&
        staticPropertyName(current as ObjectPropertyNode, source) === "constructor")
    ) {
      found = true;
      break;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return found;
}

function isUnsafeGlobalReference(
  identifier: Node & { readonly name: string },
  source: Readonly<SourceCode>,
): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable !== null && variable.defs.length > 0) return false;
  if (identifier.name === "eval" || identifier.name === "Function") return true;
  if (identifier.name === "Array") return !isSafeArrayRead(identifier);
  if (!GLOBAL_OBJECTS.has(identifier.name)) return false;
  const value = outerExpression(identifier);
  const parent = parentOf(value);
  if (parent?.type === "UnaryExpression" && parent.operator === "typeof") return false;
  if (parent?.type !== "MemberExpression" || parent.object !== value) return true;
  const key = staticPropertyName(parent, source);
  if (key === null || key === "eval" || key === "Function" || key === "constructor" || GLOBAL_OBJECTS.has(key)) {
    return true;
  }
  return key === "Array" && !isSafeArrayRead(parent);
}

function isSafeArrayRead(node: Node): boolean {
  const value = outerExpression(node);
  const parent = parentOf(value);
  if (parent === null) return false;
  if (
    (parent.type === "UnaryExpression" && parent.operator === "typeof") ||
    (parent.type === "BinaryExpression" && parent.operator === "instanceof" && parent.right === value) ||
    ((parent.type === "NewExpression" || parent.type === "CallExpression") && parent.callee === value)
  ) {
    return true;
  }
  if (parent.type !== "MemberExpression" || parent.object !== value || parent.optional) return false;
  const property = getPropertyName(parent);
  if (property === null || !SAFE_ARRAY_METHODS.has(property)) return false;
  const method = outerExpression(parent);
  const call = parentOf(method);
  return call?.type === "CallExpression" && !call.optional && call.callee === method;
}

function needsArrowBodyParens(expr: ESTree.Expression, text: string): boolean {
  return expr.type === "ObjectExpression" || expr.type === "SequenceExpression" || text.startsWith("{");
}

function needsSemicolon(after: ESTree.Statement, source: Readonly<SourceCode>): boolean {
  if (source.getText(after).endsWith(";")) return true;
  const nextToken = source.getTokenAfter(after);
  if (nextToken === null || nextToken.value === "}" || nextToken.value === ";") return false;
  const firstChar = nextToken.value[0];
  return (
    nextToken.loc.start.line === after.loc.end.line ||
    (firstChar !== undefined && ASI_HAZARD_STARTS.has(firstChar))
  );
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

function checkFirstMatchLoop(
  node: ESTree.ForOfStatement,
  after: ESTree.Statement | undefined,
  source: Readonly<SourceCode>,
): boolean {
  if (
    node.await ||
    node.left.type !== "VariableDeclaration" ||
    node.left.kind !== "const" ||
    node.left.declarations.length !== 1 ||
    node.left.declarations[0]?.id.type !== "Identifier" ||
    isNonArrayIterable(node.right, source) ||
    !isNullishReturn(after, source)
  ) {
    return false;
  }
  const statements = unwrapStatements(node.body);
  if (statements.length !== 1 || statements[0]?.type !== "IfStatement" || statements[0].alternate !== null) return false;
  const consequent = unwrapStatements(statements[0].consequent);
  if (consequent.length !== 1 || consequent[0]?.type !== "ReturnStatement" || consequent[0].argument?.type !== "Identifier") {
    return false;
  }
  const loopVar = node.left.declarations[0].id;
  const returned = consequent[0].argument;
  const loopBinding = findVariable(source.getScope(loopVar), loopVar.name);
  return (
    loopBinding !== null &&
    findVariable(source.getScope(returned), returned.name) === loopBinding &&
    !transfersControl(node.body, source)
  );
}

function isNullishReturn(statement: ESTree.Statement | undefined, source: Readonly<SourceCode>): boolean {
  if (statement?.type !== "ReturnStatement") return false;
  if (statement.argument === null) return true;
  const value = unwrapExpression(statement.argument);
  if (value.type === "Literal" && value.value === null) return true;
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

function areArrays(file: TsrsFile, nodes: readonly Node[]): boolean[] {
  const types = file.typesOf(nodes);
  const present = types.filter((type) => type !== undefined);
  const arrays = file.batch(present.map((type) => file.checker.isArrayType.gen(type)));
  let next = 0;
  return types.map((type) => type !== undefined && arrays[next++] === true);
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

function unwrapStatements(body: ESTree.Statement): readonly ESTree.Statement[] {
  return body.type === "BlockStatement" ? body.body : [body];
}

function transfersControl(node: Node, source: Readonly<SourceCode>): boolean {
  return (
    node.type === "AwaitExpression" ||
    node.type === "YieldExpression" ||
    forEachAstChild(node, source.visitorKeys, (child) => transfersControl(child, source))
  );
}
