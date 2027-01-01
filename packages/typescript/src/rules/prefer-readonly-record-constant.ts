/**
 * @fileoverview prefer-readonly-record-constant — a module constant typed `Record<K, V>` that is only read should be `Readonly<Record<K, V>>`.
 *
 * `prefer-immutable-module-constant` treats a `Record` annotation as a type it
 * cannot read and stays silent, so `const LABELS: Record<Kind, string> = {…}`
 * keeps a mutable surface. This rule covers that annotation.
 */

import type { Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { writtenMember } from "../utils/stable-value-binding.js";
import { tableTypeStaysLocal } from "../utils/table-type-uses.js";
import { getPropertyName } from "../utils/static-string.js";
import { findTypeBinding } from "../utils/type-binding.js";

const NAME = "prefer-readonly-record-constant";

const CONSTANT_NAME = /^_?[A-Z][A-Z0-9_]*$/;
const MUTATING_METHODS: ReadonlySet<string> = new Set(["add", "clear", "copyWithin", "delete", "fill", "pop", "push", "reverse", "set", "shift", "sort", "splice", "unshift"]);

/** The `Record<…>` or `Partial<Record<…>>` annotation of a module constant, when those names are the global types. */
function recordAnnotation(id: ESTree.BindingIdentifier, isGlobalType: (name: ESTree.IdentifierReference) => boolean): ESTree.TSTypeReference | null {
  const annotation = id.typeAnnotation?.typeAnnotation;
  if (annotation?.type !== "TSTypeReference" || annotation.typeName.type !== "Identifier") return null;
  if (annotation.typeName.name === "Record") return isGlobalType(annotation.typeName) ? annotation : null;
  const inner = annotation.typeArguments?.params[0];
  return annotation.typeName.name === "Partial" && annotation.typeArguments?.params.length === 1 &&
    inner?.type === "TSTypeReference" && inner.typeName.type === "Identifier" &&
    inner.typeName.name === "Record" && isGlobalType(annotation.typeName) && isGlobalType(inner.typeName) ? annotation : null;
}

/** A reference that writes into the record directly, through `Object.assign`, or through a local alias. */
function referenceMutates(
  identifier: Node,
  sourceCode: Readonly<SourceCode>,
  aliases: (declarator: ESTree.VariableDeclarator) => TsVariable | undefined,
): boolean | TsVariable {
  let value = outerExpression(identifier);
  let parent = parentOf(value);
  while (parent?.type === "LogicalExpression" || (parent?.type === "ConditionalExpression" && parent.test !== value)) {
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  if (parent?.type === "MemberExpression" && parent.object === value) return memberChainMutates(parent);
  if (parent?.type === "CallExpression" && parent.arguments[0] === value) {
    const callee = parent.callee;
    return callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Object" &&
      getPropertyName(callee) === "assign" && !hasLocalValueBinding(sourceCode, callee.object);
  }
  if (parent?.type === "VariableDeclarator" && parent.init === value) return aliases(parent) ?? false;
  return false;
}

/** `typeof table` outside `keyof` gives the table's type to another declaration, which may be written. */
function copiesTableType(identifier: Node): boolean {
  const query = parentOf(identifier);
  if (query?.type !== "TSTypeQuery") return false;
  const parent = parentOf(query);
  return parent?.type !== "TSTypeOperator" || parent.operator !== "keyof";
}

/** Whether every use after the declaration only reads an entry, so the table never reaches code that could write to it. */
function onlyReadsEntries(variable: TsVariable): boolean {
  return variable.references.every((reference) => {
    if (reference.init === true) return true;
    const value = outerExpression(reference.identifier);
    const parent = parentOf(value);
    return (parent?.type === "TSTypeQuery" && !copiesTableType(reference.identifier)) || (parent?.type === "MemberExpression" && parent.object === value);
  });
}

/** Whether `object.a.b` is written, deleted, updated or receives a mutating method call. */
function memberChainMutates(start: ESTree.MemberExpression): boolean {
  let member = start;
  let value = outerExpression(member);
  let parent = parentOf(value);
  while (parent?.type === "MemberExpression" && parent.object === value) {
    member = parent;
    value = outerExpression(member);
    parent = parentOf(value);
  }
  // Object rest reaches its pattern directly, without a Property node.
  if (parent?.type === "RestElement" && parent.parent.type === "ObjectPattern") return true;
  if (parent?.type === "CallExpression" && parent.callee === value) {
    const property = member.property;
    const name = property.type === "Identifier" && !member.computed ? property.name : property.type === "Literal" ? String(property.value) : "";
    return MUTATING_METHODS.has(name);
  }
  return writtenMember(member);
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
        "Module constant `{{name}}` is typed `{{type}}<…>` but never written. {{advice}} so the lookup table cannot be mutated through the binding.",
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
          const result = referenceMutates(reference.identifier, context.sourceCode, aliasOf);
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
          if (statement.type === "ExportDefaultDeclaration" && statement.declaration.type === "Identifier") {
            exportedNames.add(statement.declaration.name);
          }
          if (statement.type !== "ExportNamedDeclaration" || statement.source !== null || statement.exportKind === "type") continue;
          for (const specifier of statement.specifiers) {
            if (specifier.exportKind !== "type" && specifier.local.type === "Identifier") exportedNames.add(specifier.local.name);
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
        const annotation = recordAnnotation(id, isGlobalType);
        if (annotation === null) return;
        const variable = context.sourceCode.getDeclaredVariables(node)[0] as TsVariable | undefined;
        if (variable === undefined || mutated(variable)) return;
        // Without a constant's name, a private table that leaves the module may be a cache that its receiver fills.
        if (!exported && !CONSTANT_NAME.test(id.name) && !onlyReadsEntries(variable)) return;
        const type = annotation.typeName.type === "Identifier" ? annotation.typeName.name : "Record";
        const readonlyAvailable = findTypeBinding(context.sourceCode.getScope(annotation), "Readonly") === null;
        context.report({
          node: id,
          messageId: "readonlyRecord",
          data: { name: id.name, type, advice: readonlyAvailable ? `Type it \`Readonly<${type}<…>>\`` : "Use a readonly mapped type" },
          ...(!exported && readonlyAvailable && tableTypeStaysLocal(variable, context.sourceCode, { spreadIsSafe: true, acceptsRead: () => true }) && {
            fix: (fixer: Fixer) => fixer.replaceText(annotation, `Readonly<${context.sourceCode.getText(annotation)}>`),
          }),
        });
      },
    };
  },
});
