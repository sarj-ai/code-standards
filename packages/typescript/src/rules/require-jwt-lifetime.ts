/**
 * @fileoverview require-jwt-lifetime — Require a lifetime when verifying or decrypting a JWT.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { isNullish, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, scopedStaticString, staticPropertyName, staticString } from "../utils/static-string.js";

const NAME = "require-jwt-lifetime";
const JOSE_VERIFIERS: ReadonlySet<string> = new Set(["jwtVerify", "jwtDecrypt"]);
const MUTATING_ARRAY_METHODS: ReadonlySet<string> = new Set(["push", "unshift", "splice", "fill", "copyWithin"]);
const NON_FINITE_IDENTIFIERS: ReadonlySet<string> = new Set(["NaN", "Infinity"]);
const MAX_RESOLVE_DEPTH = 6;

type Identifier = Extract<Node, { type: "Identifier" }>;

interface ResolvedProperties {
  readonly entries: Map<string, Node>;
  readonly complete: boolean;
}

function isJoseValueImport(declaration: Node): boolean {
  return declaration.type === "ImportDeclaration" && declaration.importKind !== "type" && declaration.source.value === "jose";
}

function isAbsentValue(node: Node): boolean {
  const value = unwrapExpression(node);
  return isNullish(value) || (value.type === "UnaryExpression" && value.operator === "void");
}

function isNonFiniteNumber(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") return NON_FINITE_IDENTIFIERS.has(value.name);
  if (value.type === "UnaryExpression" && (value.operator === "+" || value.operator === "-")) {
    return isNonFiniteNumber(value.argument);
  }
  return false;
}

function resolveLocalConstInit(node: Node, sourceCode: SourceCode, seen: Set<TsVariable>, depth: number): Node {
  let current = unwrapExpression(node);
  let remaining = MAX_RESOLVE_DEPTH - depth;
  while (current.type === "Identifier" && remaining > 0) {
    if (current.name === "undefined" || NON_FINITE_IDENTIFIERS.has(current.name)) return current;
    const binding = findVariable(sourceCode.getScope(current), current.name);
    if (binding === null || seen.has(binding) || binding.defs.length !== 1) return current;
    const definition = binding.defs[0];
    if (definition?.type !== "Variable") return current;
    const declarator = definition.node as ESTree.VariableDeclarator;
    if (declarator.id.type !== "Identifier" || declarator.init === null || isBindingMutated(binding)) return current;
    seen.add(binding);
    current = unwrapExpression(declarator.init);
    remaining -= 1;
  }
  return current;
}

function isBindingMutated(binding: TsVariable): boolean {
  return binding.references.some(reference => {
    if (reference.isWrite() && reference.init !== true) return true;
    const refNode = outerExpression(reference.identifier);
    const parent = parentOf(refNode);
    return isMemberMutation(parent, refNode) || isObjectAssignTarget(parent, refNode);
  });
}

function isMemberMutation(parent: Node | null, refNode: Node): boolean {
  if (parent?.type !== "MemberExpression" || parent.object !== refNode) return false;
  const outerMember = outerExpression(parent);
  const memberParent = parentOf(outerMember);
  if (
    (memberParent?.type === "AssignmentExpression" && memberParent.left === outerMember) ||
    (memberParent?.type === "UnaryExpression" && memberParent.operator === "delete")
  ) {
    return true;
  }
  if (memberParent?.type !== "CallExpression" || memberParent.callee !== outerMember) return false;
  const method = getPropertyName(parent);
  return method !== null && MUTATING_ARRAY_METHODS.has(method);
}

function isObjectAssignTarget(parent: Node | null, refNode: Node): boolean {
  if (parent?.type !== "CallExpression" || parent.arguments[0] !== refNode) return false;
  const callee = unwrapExpression(parent.callee);
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" &&
    callee.object.name === "Object" && getPropertyName(callee) === "assign";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Require an expiration claim or a maximum token age when verifying or decrypting a JWT.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: { lifetime: "Require the JWT exp claim or set maxTokenAge in the verification options." },
  },
  createOnce(context) {
    function isVerifier(node: Node): boolean {
      node = unwrapExpression(node);
      if (node.type === "Identifier") return isNamedVerifierImport(node);
      const memberName = node.type === "MemberExpression" ? getPropertyName(node) : null;
      return memberName !== null && JOSE_VERIFIERS.has(memberName) &&
        node.type === "MemberExpression" && node.object.type === "Identifier" && isJoseNamespace(node.object);
    }
    function isNamedVerifierImport(node: Identifier): boolean {
      const variable = findVariable(context.sourceCode.getScope(node), node.name);
      const specifier = variable?.defs.length === 1 ? variable.defs[0]?.node : undefined;
      return specifier?.type === "ImportSpecifier" && specifier.importKind !== "type" &&
        specifier.imported.type === "Identifier" && JOSE_VERIFIERS.has(specifier.imported.name) &&
        isJoseValueImport(specifier.parent);
    }
    function isJoseNamespace(node: Identifier): boolean {
      const specifier = findVariable(context.sourceCode.getScope(node), node.name)?.defs[0]?.node;
      return specifier?.type === "ImportNamespaceSpecifier" && isJoseValueImport(specifier.parent);
    }
    function missingLifetime(options: ESTree.Argument | undefined): boolean {
      if (options === undefined) return true;
      const resolved = resolveLocalConstInit(options, context.sourceCode, new Set(), 0);
      if (isAbsentValue(resolved)) return true;
      const parsed = resolveOptionsObject(resolved, new Set(), 0);
      if (parsed === null) return false;
      const maxAge = parsed.entries.get("maxTokenAge");
      const requiredClaims = parsed.entries.get("requiredClaims");
      if (!parsed.complete) {
        return maxAge !== undefined && requiredClaims !== undefined &&
          !hasMaxAge(maxAge) && !hasExpirationClaim(requiredClaims, new Set(), 0);
      }
      return !hasMaxAge(maxAge) && !hasExpirationClaim(requiredClaims, new Set(), 0);
    }
    function resolveOptionsObject(node: Node, seen: Set<TsVariable>, depth: number): ResolvedProperties | null {
      if (depth >= MAX_RESOLVE_DEPTH) return null;
      const value = resolveLocalConstInit(node, context.sourceCode, seen, depth);
      if (value.type !== "ObjectExpression") return null;
      const entries = new Map<string, Node>();
      let complete = true;
      for (const property of value.properties) {
        if (property.type === "SpreadElement") {
          complete = applySpread(property.argument, entries, seen, depth, complete);
          continue;
        }
        if (property.kind !== "init" || property.method) return null;
        const name = staticPropertyName(property, context.sourceCode);
        if (name === null || name === "__proto__") return null;
        entries.set(name, unwrapExpression(property.value));
      }
      return { entries, complete };
    }
    function applySpread(
      argument: Node,
      entries: Map<string, Node>,
      seen: Set<TsVariable>,
      depth: number,
      complete: boolean,
    ): boolean {
      const spread = resolveOptionsObject(argument, new Set(seen), depth + 1);
      if (spread === null) {
        entries.clear();
        return false;
      }
      if (!spread.complete) {
        entries.clear();
        complete = false;
      }
      for (const [key, entryValue] of spread.entries) entries.set(key, entryValue);
      return complete;
    }
    function hasMaxAge(value: Node | undefined): boolean {
      if (value === undefined) return false;
      const resolved = resolveLocalConstInit(value, context.sourceCode, new Set(), 0);
      if (isAbsentValue(resolved) || isNonFiniteNumber(resolved)) return false;
      const duration = staticString(resolved);
      if (duration !== null) return duration.trim() !== "";
      if (resolved.type === "Literal") return typeof resolved.value === "number" && Number.isFinite(resolved.value);
      return true;
    }
    function hasExpirationClaim(value: Node | undefined, seen: Set<TsVariable>, depth: number): boolean {
      if (value === undefined) return false;
      if (depth >= MAX_RESOLVE_DEPTH) return true;
      const resolved = resolveLocalConstInit(value, context.sourceCode, seen, depth);
      if (isAbsentValue(resolved) || resolved.type === "Literal") return false;
      if (resolved.type !== "ArrayExpression") return true;
      return resolved.elements.some(element => {
        if (element === null) return false;
        if (element.type === "SpreadElement") {
          return hasExpirationClaim(element.argument, new Set(seen), depth + 1);
        }
        const claim = resolveLocalConstInit(element, context.sourceCode, new Set(seen), depth + 1);
        if (isAbsentValue(claim)) return false;
        const text = scopedStaticString(claim, context.sourceCode);
        if (text !== null) return text === "exp";
        return claim.type !== "Literal";
      });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isGeneratedFile(file, context.sourceCode.text) && !isTestFile(file) &&
          context.sourceCode.ast.body.some(isJoseValueImport);
      },
      CallExpression(node) {
        if (!isVerifier(node.callee) || node.arguments.slice(0, 3).some(argument => argument.type === "SpreadElement") ||
          !missingLifetime(node.arguments[2])) return;
        context.report({ node, messageId: "lifetime" });
      },
    };
  },
});
