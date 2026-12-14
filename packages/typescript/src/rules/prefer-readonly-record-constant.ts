/**
 * @fileoverview prefer-readonly-record-constant — a module constant typed `Record<K, V>` that is only read should be `Readonly<Record<K, V>>`.
 *
 * `prefer-immutable-module-constant` treats a `Record` annotation as a type it
 * cannot read and stays silent, so `const LABELS: Record<Kind, string> = {…}`
 * keeps a mutable surface. This rule covers that annotation.
 */

import type { Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type TsVariable } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findTypeBinding } from "../utils/type-binding.js";

const NAME = "prefer-readonly-record-constant";

const CONSTANT_NAME = /^_?[A-Z][A-Z0-9_]*$/;
const MUTATING_METHODS: ReadonlySet<string> = new Set(["add", "clear", "delete", "fill", "pop", "push", "reverse", "set", "shift", "sort", "splice", "unshift"]);

/** The `Record<…>` or `Partial<Record<…>>` annotation of a module constant, when those names are the global types. */
function recordAnnotation(id: ESTree.BindingIdentifier, isGlobalType: (name: ESTree.IdentifierReference) => boolean): ESTree.TSTypeReference | null {
  const annotation = id.typeAnnotation?.typeAnnotation;
  if (annotation?.type !== "TSTypeReference" || annotation.typeName.type !== "Identifier" || !isGlobalType(annotation.typeName)) return null;
  if (annotation.typeName.name === "Record") return annotation;
  const inner = annotation.typeArguments?.params[0];
  return annotation.typeName.name === "Partial" && annotation.typeArguments?.params.length === 1 &&
    inner?.type === "TSTypeReference" && inner.typeName.type === "Identifier" &&
    inner.typeName.name === "Record" && isGlobalType(inner.typeName) ? annotation : null;
}

/** A reference that writes into the record directly, through `Object.assign`, or through a local alias. */
function referenceMutates(identifier: Node, aliases: (declarator: ESTree.VariableDeclarator) => TsVariable | undefined): boolean | TsVariable {
  const parent = identifier.parent;
  if (parent?.type === "MemberExpression" && parent.object === identifier) return memberChainMutates(parent);
  if (parent?.type === "CallExpression" && parent.arguments[0] === identifier) {
    const callee = parent.callee;
    return callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Object" &&
      callee.property.type === "Identifier" && callee.property.name === "assign";
  }
  if (parent?.type === "VariableDeclarator" && parent.init === identifier) return aliases(parent) ?? false;
  return false;
}

/** Whether `object.a.b` is written, deleted, updated or receives a mutating method call. */
function memberChainMutates(start: ESTree.MemberExpression): boolean {
  let member = start;
  while (member.parent.type === "MemberExpression" && member.parent.object === member) member = member.parent;
  const parent = member.parent;
  if (parent.type === "AssignmentExpression") return parent.left === member;
  if (parent.type === "UpdateExpression") return parent.argument === member;
  if (parent.type === "UnaryExpression") return parent.operator === "delete" && parent.argument === member;
  if (parent.type === "ArrayPattern") return true;
  if (parent.type === "Property") return parent.value === member && parent.parent.type === "ObjectPattern";
  if (parent.type === "ForOfStatement" || parent.type === "ForInStatement") return parent.left === member;
  const property = member.property;
  const name = property.type === "Identifier" && !member.computed ? property.name : property.type === "Literal" ? String(property.value) : "";
  return parent.type === "CallExpression" && parent.callee === member && MUTATING_METHODS.has(name);
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Type a read-only module Record constant as Readonly<Record<…>>.",
      url: docsUrl(NAME),
    },
    schema: [],
    defaultOptions: [],
    messages: {
      readonlyRecord:
        "Module constant `{{name}}` is typed `{{type}}<…>` but never written. Type it `Readonly<{{type}}<…>>` so the lookup table cannot be mutated through the binding.",
    },
  },
  createOnce(context) {
    const exportedNames = new Set<string>();
    const isGlobalType = (name: ESTree.IdentifierReference): boolean => findTypeBinding(context.sourceCode.getScope(name), name.name) === null;
    const aliasOf = (declarator: ESTree.VariableDeclarator): TsVariable | undefined =>
      declarator.id.type === "Identifier" ? context.sourceCode.getDeclaredVariables(declarator)[0] as TsVariable | undefined : undefined;
    const mutated = (root: TsVariable): boolean => {
      const pending = [root];
      const seen = new Set<TsVariable>();
      for (let variable = pending.pop(); variable !== undefined; variable = pending.pop()) {
        if (seen.has(variable)) continue;
        seen.add(variable);
        for (const reference of variable.references) {
          if (reference.isWrite() && !reference.init) return true;
          const result = referenceMutates(reference.identifier, aliasOf);
          if (result === true) return true;
          if (result !== false) pending.push(result);
        }
      }
      return false;
    };
    return {
      before() {
        if (
          /\.[cm]?jsx?$/i.test(context.filename) ||
          isTestFile({ filename: context.filename, cwd: context.cwd }) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.getText())
        ) {
          return false;
        }
        exportedNames.clear();
        return undefined;
      },
      Program(node: ESTree.Program): void {
        for (const statement of node.body) {
          if (statement.type !== "ExportNamedDeclaration" || statement.source !== null || statement.exportKind === "type") continue;
          for (const specifier of statement.specifiers) {
            if (specifier.local.type === "Identifier") exportedNames.add(specifier.local.name);
          }
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const declaration = node.parent;
        if (declaration.type !== "VariableDeclaration" || declaration.kind !== "const" || node.id.type !== "Identifier" || node.init === null) return;
        const container = declaration.parent;
        const directlyExported = container.type === "ExportNamedDeclaration" && container.parent.type === "Program";
        if (container.type !== "Program" && !directlyExported) return;
        const id = node.id;
        const exported = directlyExported || exportedNames.has(id.name);
        if (!exported && !CONSTANT_NAME.test(id.name)) return;
        const annotation = recordAnnotation(id, isGlobalType);
        if (annotation === null) return;
        const variable = context.sourceCode.getDeclaredVariables(node)[0] as TsVariable | undefined;
        if (variable === undefined || mutated(variable)) return;
        const type = context.sourceCode.getText(annotation);
        context.report({
          node: id,
          messageId: "readonlyRecord",
          data: { name: id.name, type: annotation.typeName.type === "Identifier" ? annotation.typeName.name : "Record" },
          ...(!exported && { fix: (fixer: Fixer) => fixer.replaceText(annotation, `Readonly<${type}>`) }),
        });
      },
    };
  },
});
