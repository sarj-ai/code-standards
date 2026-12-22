/**
 * @fileoverview no-growing-array-spread-in-loop — review repeated copies of a growing local array in loops.
 *
 * The rule needs a TypeScript program to prove the copied binding and the loop
 * input are arrays. tsrs (`tsrsServices`) provides one when type-aware linting
 * is on; otherwise `before()` skips the file, as the original returns no
 * visitors without `parserServices.program`. The type-aware check comes first,
 * so untyped runs skip the generated-file check and whole-tree `eval` scan the
 * original runs before it (neither can change the result).
 *
 * The walk applies every untyped condition and keeps the assignments that pass;
 * `Program:exit` asks whether both bindings are arrays in one batch, after the
 * original's whole-tree `eval` scan, which only files with candidates now pay
 * for. The original checks are pure, so their order does not change the
 * reports.
 *
 * The `bucket` branch reports `M.set(k, [...(M.get(k) ?? []), x])` copies of a
 * fresh local `new Map()` bucket, also through `new Set([...])` and through a
 * local helper that is only ever called directly. Owning that Map proves it is
 * native, so it needs no type batch, but it keeps the same gates and `eval` skip.
 */
import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile } from "../utils/paths.js";
import { enclosingFunction, isConstDeclaration, stableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices, type TsrsServices } from "../utils/tsrs-services.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";

type Identifier = Extract<Node, { type: "Identifier" }>;

function nearestLoop(node: Node): Node | null {
  const owner = enclosingFunction(node);
  for (let current = parentOf(node); current !== null && current !== owner; current = parentOf(current)) {
    if (current.type === "ForOfStatement" || current.type === "ForInStatement" || current.type === "ForStatement" ||
      current.type === "WhileStatement" || current.type === "DoWhileStatement") return current;
  }
  return null;
}

/** The outermost loop around `node` that starts after `definition`: no later pass can change what is read after it. */
function settledLoop(node: Node, definition: Node): Node | null {
  let settled: Node | null = null;
  for (let loop = nearestLoop(node); loop !== null && definition.range[1] < loop.range[0]; loop = nearestLoop(loop)) settled = loop;
  return settled;
}

function isLiteralLoop(loop: Node): boolean {
  return loop.type === "ForOfStatement" && unwrapExpression(loop.right).type === "ArrayExpression";
}

interface PrefixCopy {
  readonly left: Identifier;
  readonly prefix: ESTree.SpreadElement;
  readonly copied: Identifier;
  readonly appended: ESTree.ArrayExpression["elements"];
}

/** Find a leading prefix spread and the elements after it. */
function prefixCopy(node: ESTree.AssignmentExpression): PrefixCopy | null {
  if (node.operator !== "=" || node.left.type !== "Identifier") return null;
  const value = unwrapExpression(node.right);
  if (value.type !== "ArrayExpression" || value.elements.length < 2) return null;
  const [prefix, ...appended] = value.elements;
  if (prefix?.type !== "SpreadElement") return null;
  const copied = unwrapExpression(prefix.argument);
  return copied.type === "Identifier" ? { left: node.left, prefix, copied, appended } : null;
}

/** A private `let name = []` declarator. */
function emptyLetArray(definition: Node | undefined): ESTree.VariableDeclarator | null {
  if (definition?.type !== "VariableDeclarator") return null;
  const declaration = parentOf(definition) as ESTree.VariableDeclaration;
  return definition.id.type === "Identifier" && declaration.kind === "let" &&
    parentOf(declaration)?.type !== "ExportNamedDeclaration" &&
    definition.init?.type === "ArrayExpression" && definition.init.elements.length === 0 ? definition : null;
}

function appendOnlyBody(
  sourceCode: SourceCode,
  body: ESTree.Statement,
  assignment: ESTree.AssignmentExpression,
  appended: PrefixCopy["appended"],
): boolean {
  const statements = body.type === "BlockStatement" ? body.body : [body];
  const last = statements.at(-1);
  if (statements.length > 2 || last?.type !== "ExpressionStatement" || last.expression !== assignment) return false;
  const setup = statements.length === 2 ? statements[0] : undefined;
  if (setup !== undefined && (setup.type !== "VariableDeclaration" || setup.declarations.length !== 1)) return false;
  const declaration = setup?.declarations[0];
  let usesSetup = declaration === undefined;
  for (const element of appended) {
    if (element === null) return false;
    if (element.type !== "SpreadElement") continue;
    const local = localAppendDeclaration(sourceCode, element.argument);
    if (local === null) return false;
    usesSetup ||= local === declaration;
  }
  return usesSetup;
}

/** A fresh nonempty literal whose local const binding is only ever spread here. */
function localAppendDeclaration(sourceCode: SourceCode, argument: Node): ESTree.VariableDeclarator | null {
  const identifier = unwrapExpression(argument);
  // Unicorn's no-useless-spread already reports a directly spread array literal.
  if (identifier.type !== "Identifier") return null;
  const local = stableConstInitializer(sourceCode, identifier);
  if (local === null || local.variable.scope.type === "global" ||
    enclosingFunction(local.declaration) !== enclosingFunction(identifier) ||
    local.declaration.parent?.parent?.type === "ExportNamedDeclaration") return null;
  const value = unwrapExpression(local.value);
  if (value.type !== "ArrayExpression" || value.elements.length === 0 ||
    value.elements.some((element) => element === null || element.type === "SpreadElement")) return null;
  return local.variable.references.every((reference) =>
    reference.init === true || typeOnlyReference(reference) || reference.identifier === identifier
  ) ? local.declaration : null;
}

/** Only the loop writes the array, and it is read only after every enclosing loop in the same function. */
function onlyGrownHere(variable: TsVariable, { left, copied }: PrefixCopy, definition: Node, loop: Node): boolean {
  const owner = enclosingFunction(definition);
  const settled = settledLoop(left, definition) ?? loop;
  return variable.references.every((reference) => {
    if (reference.init === true || typeOnlyReference(reference)) return true;
    if (reference.isWrite()) return reference.identifier === left;
    if (reference.identifier === copied) return true;
    const parent = parentOf(reference.identifier);
    return parent?.type !== "ExportSpecifier" && parent?.type !== "ExportDefaultDeclaration" &&
      reference.identifier.range[0] >= settled.range[1] && enclosingFunction(reference.identifier) === owner;
  });
}

/** `M.set(K, [...(M.get(K') ?? []), plain...])`, or the same array in `new Set(...)`: the receivers, keys and copied bucket spread. */
function bucketCopy(sourceCode: SourceCode, statement: ESTree.ExpressionStatement) {
  const store = methodCall(statement.expression, "set");
  const [key, stored] = store?.call.arguments ?? [];
  if (store === null || store.call.arguments.length !== 2 || key === undefined || stored === undefined) return null;
  const direct = unwrapExpression(stored);
  const [items, extra] = globalNew(sourceCode, direct, "Set")?.arguments ?? [];
  const value = items === undefined || extra !== undefined ? direct : unwrapExpression(items);
  if (value.type !== "ArrayExpression" || value.elements.length < 2) return null;
  const [prefix, ...appended] = value.elements;
  if (prefix?.type !== "SpreadElement" || appended.some((element) => element === null || element.type === "SpreadElement")) return null;
  const fallback = unwrapExpression(prefix.argument);
  if (fallback.type !== "LogicalExpression" || (fallback.operator !== "??" && fallback.operator !== "||")) return null;
  const empty = unwrapExpression(fallback.right);
  const lookup = methodCall(unwrapExpression(fallback.left), "get");
  if (lookup?.call.arguments.length !== 1 || empty.type !== "ArrayExpression" || empty.elements.length !== 0) return null;
  return { store: store.receiver, lookup: lookup.receiver, key, lookupKey: lookup.call.arguments[0], prefix };
}

/** A non-optional `receiver.name(...)` call on a plain identifier. */
function methodCall(node: Node, name: string): { readonly receiver: Identifier; readonly call: ESTree.CallExpression } | null {
  if (node.type !== "CallExpression" || node.optional) return null;
  const callee = node.callee;
  return callee.type === "MemberExpression" && !callee.optional && !callee.computed &&
    callee.object.type === "Identifier" && callee.property.type === "Identifier" && callee.property.name === name
    ? { receiver: callee.object, call: node }
    : null;
}

/** `new name(...)` of the unshadowed global. */
function globalNew(sourceCode: SourceCode, node: Node, name: string): ESTree.NewExpression | null {
  return node.type === "NewExpression" && node.callee.type === "Identifier" && node.callee.name === name &&
    !hasLocalValueBinding(sourceCode, node.callee) ? node : null;
}

/** The last loop or helper call that grows buckets, when a loop of unknown extent repeats the copy. */
function bucketGrowth(sourceCode: SourceCode, statement: Node, definition: Node, owner: Node): Node | null {
  const scope = enclosingFunction(statement);
  if (scope === null) return null;
  const calls = scope === owner ? [statement] : helperCalls(sourceCode, scope, owner);
  if (calls === null) return null;
  const inner = scope === owner ? null : nearestLoop(statement);
  const loops = [inner, ...calls.map((call) => (settledLoop(call, definition) === null ? null : nearestLoop(call)))];
  if (!loops.some((loop) => loop !== null && !isLiteralLoop(loop))) return null;
  return calls.map((call) => settledLoop(call, definition) ?? call)
    .reduce<Node | null>((last, node) => (last === null || node.range[1] > last.range[1] ? node : last), null);
}

/** The direct calls of a synchronous helper declared in `owner`, or null when the helper can also run another way. */
function helperCalls(sourceCode: SourceCode, helper: Node, owner: Node): Node[] | null {
  const parent = parentOf(helper);
  if ((helper.type !== "FunctionDeclaration" && helper.type !== "ArrowFunctionExpression" && helper.type !== "FunctionExpression") ||
    helper.async || helper.generator || (helper.type === "FunctionExpression" && helper.id !== null) || parent === null || enclosingFunction(helper) !== owner) return null;
  const id = helper.type === "FunctionDeclaration" ? helper.id
    : parent.type === "VariableDeclarator" && isConstDeclaration(parentOf(parent)) ? parent.id : null;
  if (id?.type !== "Identifier") return null;
  const variable = findVariable(sourceCode.getScope(parent), id.name);
  if (variable?.defs.length !== 1) return null;
  const calls: Node[] = [];
  for (const reference of variable.references) {
    if (reference.init === true || typeOnlyReference(reference)) continue;
    const call = parentOf(reference.identifier);
    if (call?.type !== "CallExpression" || call.callee !== reference.identifier || enclosingFunction(call) !== owner ||
      inClassBody(call, owner)) return null;
    calls.push(call);
  }
  return calls;
}

/** Whether a class in `owner` holds the node: a field initializer runs later than its position. */
function inClassBody(node: Node, owner: Node): boolean {
  for (let current = parentOf(node); current !== null && current !== owner; current = parentOf(current)) {
    if (current.type === "ClassBody") return true;
  }
  return false;
}

/** The local `const M = new Map()` declarator of the unshadowed global Map. */
function freshMapDeclarator(sourceCode: SourceCode, variable: TsVariable): ESTree.VariableDeclarator | null {
  const definition = variable.defs[0]?.node;
  if (variable.defs.length !== 1 || definition?.type !== "VariableDeclarator" || definition.id.type !== "Identifier" ||
    !isConstDeclaration(parentOf(definition)) || definition.init === null) return null;
  const init = unwrapExpression(definition.init);
  return globalNew(sourceCode, init, "Map")?.arguments.length === 0 ? definition : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Review repeated prefix copies of a growing fresh local array inside a loop.",
      url: docsUrl("no-growing-array-spread-in-loop"),
    },
    schema: [],
    messages: {
      copy: "This loop copies the growing array prefix. Consider appending into its fresh local output; preserve retained snapshots and observations.",
      bucket: "This loop copies the whole Map bucket on each append. Consider appending to the bucket in place; preserve retained bucket snapshots.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let tsrs: TsrsServices | null = null;
    /** Reports that wait for `left` and `right` to be arrays. */
    let candidates: { readonly prefix: Node; readonly left: Node; readonly right: Node }[] = [];
    /** Bucket copies, which need no types. */
    let buckets: Node[] = [];

    /** Whether each node's type is an array, in one tsrs batch. */
    function areArrays(file: TsrsFile, nodes: readonly Node[]): boolean[] {
      const types = file.typesOf(nodes);
      const present = types.filter((type) => type !== undefined);
      const arrays = file.batch(present.map((type) => file.checker.isArrayType.gen(type)));
      let next = 0;
      // A node tsrs cannot map has no type, as the checker's error type is no array.
      return types.map((type) => type !== undefined && arrays[next++] === true);
    }

    function check(node: ESTree.AssignmentExpression): void {
      const copy = prefixCopy(node);
      if (copy === null) return;
      const { left, prefix, copied } = copy;
      const variable = findVariable(sourceCode.getScope(left), left.name);
      if (variable === null || variable.defs.length !== 1 || variable.scope.type === "global" ||
        findVariable(sourceCode.getScope(copied), copied.name) !== variable) return;
      const definition = emptyLetArray(variable.defs[0]?.node);
      const loop = definition === null ? null : growthLoop(node, definition, copy.appended);
      if (definition !== null && loop !== null && onlyGrownHere(variable, copy, definition, loop)) {
        candidates.push({ prefix, left, right: loop.right });
      }
    }

    /** A repeated copy of a fresh local Map's bucket that nothing else reads until the buckets stop growing. */
    function checkBucket(statement: ESTree.ExpressionStatement): void {
      const copy = bucketCopy(sourceCode, statement);
      if (copy === null || copy.lookupKey === undefined || !sameKey(copy.key, copy.lookupKey)) return;
      const variable = findVariable(sourceCode.getScope(copy.store), copy.store.name);
      if (variable === null || findVariable(sourceCode.getScope(copy.lookup), copy.lookup.name) !== variable) return;
      const definition = freshMapDeclarator(sourceCode, variable);
      const owner = definition === null ? null : enclosingFunction(definition);
      if (definition === null || owner === null) return;
      const growth = bucketGrowth(sourceCode, statement, definition, owner);
      if (growth === null) return;
      const onlyCopiedHere = variable.references.every((reference) =>
        reference.init === true || typeOnlyReference(reference) ||
        reference.identifier === copy.store || reference.identifier === copy.lookup ||
        (reference.identifier.range[0] >= growth.range[1] && readsAfterGrowth(reference.identifier, owner, growth)));
      if (onlyCopiedHere) buckets.push(copy.prefix);
    }

    /** A later read in the owner, or in a later closure that cannot exist before the only pass of the growth ends. */
    function readsAfterGrowth(identifier: Node, owner: Node, growth: Node): boolean {
      let outermost: Node | null = null;
      for (let current = enclosingFunction(identifier); current !== null && current !== owner; current = enclosingFunction(current)) {
        outermost = current;
      }
      return outermost === null ||
        (outermost.type !== "FunctionDeclaration" && outermost.range[0] >= growth.range[1] && nearestLoop(growth) === null);
    }

    /** Whether two keys name the same variable, through the same plain property chain. */
    function sameKey(left: Node, right: Node): boolean {
      left = unwrapExpression(left);
      right = unwrapExpression(right);
      if (left.type === "Identifier" && right.type === "Identifier") {
        const variable = findVariable(sourceCode.getScope(left), left.name);
        return variable !== null && variable === findVariable(sourceCode.getScope(right), right.name);
      }
      return left.type === "MemberExpression" && right.type === "MemberExpression" &&
        !left.optional && !right.optional && !left.computed && !right.computed &&
        left.property.type === "Identifier" && right.property.type === "Identifier" &&
        left.property.name === right.property.name && sameKey(left.object, right.object);
    }

    /** The later `for...of` over an input of unknown extent with an append-only body. */
    function growthLoop(node: ESTree.AssignmentExpression, definition: Node, appended: PrefixCopy["appended"]): ESTree.ForOfStatement | null {
      const loop = nearestLoop(node);
      if (loop?.type !== "ForOfStatement" || definition.range[1] >= loop.range[0] ||
        enclosingFunction(definition) !== enclosingFunction(loop)) return null;
      return inputHasUnknownExtent(loop.right) && appendOnlyBody(sourceCode, loop.body, node, appended) ? loop : null;
    }

    function inputHasUnknownExtent(node: Node, seen = new Set<Node>()): boolean {
      if (node.type !== "Identifier" || seen.has(node)) return false;
      seen.add(node);
      const variable = findVariable(sourceCode.getScope(node), node.name);
      if (variable === null || variable.defs.length !== 1) return false;
      const definition = variable.defs[0];
      if (definition?.type === "Parameter" || definition?.type === "ImportBinding") return true;
      const local = stableConstInitializer(sourceCode, node);
      if (local !== null) return inputHasUnknownExtent(local.value, seen);
      return definition?.node.type === "VariableDeclarator" && definition.node.init === null;
    }

    return {
      before(): boolean {
        candidates = [];
        buckets = [];
        tsrs = tsrsServices(context);
        if (tsrs === null) return false;
        sourceCode = context.sourceCode;
        return !isGeneratedFile({ filename: context.filename, cwd: context.cwd }, sourceCode.text);
      },
      AssignmentExpression: check,
      ExpressionStatement: checkBucket,
      "Program:exit"() {
        // The original skips files that mention `eval`; only files with candidates need the whole-tree scan.
        if (tsrs === null || candidates.length + buckets.length === 0 || hasIdentifierNamed(sourceCode, "eval")) return;
        for (const prefix of buckets) context.report({ node: prefix, messageId: "bucket" });
        if (candidates.length === 0) return;
        const arrays = tsrs.run((file) => areArrays(file, candidates.flatMap((candidate) => [candidate.left, candidate.right])));
        if (arrays === null) return;
        candidates.forEach((candidate, i) => {
          if (arrays[2 * i] === true && arrays[2 * i + 1] === true) context.report({ node: candidate.prefix, messageId: "copy" });
        });
      },
    };
  },
});
