/**
 * @fileoverview named-child-schema-type — reuse the complete type of a named child passed to a Zod record.
 *
 * Port of the 18.x `named-child-schema-type` rule. Same algorithm; the
 * generated-file gate runs in `before()`, which also resets the per-file Zod
 * namespaces. Oxlint sets an absent `typeArguments` to `null` where TS-ESTree
 * leaves it `undefined`; both count as absent here.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";

const NAME = "named-child-schema-type";

const UNRESOLVED_TYPE_NODES: ReadonlySet<string> = new Set([
  "TSTypeQuery", "TSImportType", "TSTypeParameter",
  "TSAnyKeyword", "TSUnknownKeyword",
]);

const WRAPPER_TYPES: ReadonlyMap<string, string> = new Map([
  ["optional", "ZodOptional"],
  ["nullable", "ZodNullable"],
  ["default", "ZodDefault"],
  ["prefault", "ZodPrefault"],
  ["catch", "ZodCatch"],
  ["readonly", "ZodReadonly"],
]);

const RECORD_FACTORIES: ReadonlySet<string> = new Set(["record", "looseRecord", "partialRecord"]);

function typeName(type: ESTree.TSTypeReference): string | null {
  return type.typeName.type === "TSQualifiedName" ? type.typeName.right.name : null;
}

function isModuleConst(node: ESTree.VariableDeclarator): boolean {
  const declaration = parentOf(node) as ESTree.VariableDeclaration;
  if (declaration.kind !== "const" || node.id.type !== "Identifier") return false;
  const parent = parentOf(declaration);
  return parent?.type === "Program" ||
    (parent?.type === "ExportNamedDeclaration" && parentOf(parent)?.type === "Program");
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Reference a named Zod record child's complete schema type instead of repeating its explicit annotation.", url: docsUrl(NAME) },
    schema: [],
    messages: { namedChildType: "Use `typeof {{name}}` or one shared named type alias for this exact child contract; keep the outer schema annotation and runtime operations." },
  },
  createOnce(context) {
    let source: SourceCode;
    let namespaces = new Set<TsVariable>();
    const bindingOf = (node: Identifier): TsVariable | null =>
      findVariable(source.getScope(node), node.name);

    function namespaceOf(type: ESTree.TSTypeReference): TsVariable | null {
      if (type.typeName.type !== "TSQualifiedName" || type.typeName.left.type !== "Identifier") return null;
      const binding = bindingOf(type.typeName.left);
      return binding !== null && namespaces.has(binding) ? binding : null;
    }

    function closedType(node: Node, namespace: TsVariable): boolean {
      if (UNRESOLVED_TYPE_NODES.has(node.type) || node.type === "TSTypeReference" && namespaceOf(node) !== namespace) return false;
      return !forEachOwnAstChild(node, (child) => !closedType(child, namespace));
    }

    function inspectChild(argument: Node, repeated: ESTree.TSType, namespace: TsVariable, parent: ESTree.VariableDeclarator): boolean {
      if (argument.type !== "Identifier" || repeated.type !== "TSTypeReference" || (repeated.typeArguments === undefined || repeated.typeArguments === null) || repeated.typeName.type !== "TSQualifiedName" || /^(?:ZodType|ZodSchema|ZodTypeAny)$/u.test(repeated.typeName.right.name)) return false;
      const annotation = earlierChildAnnotation(argument, namespace, parent);
      if (annotation === null || source.getCommentsInside(repeated).length > 0 || source.getCommentsBefore(repeated).length > 0 || !sameTokens(annotation, repeated)) return false;
      context.report({
        node: repeated,
        messageId: "namedChildType",
        data: { name: argument.name },
        fix: (fixer) => fixer.replaceText(repeated, `typeof ${source.getText(argument)}`),
      });
      return true;
    }

    /** The closed explicit annotation of a module schema `argument` names, declared above `parent` from the same namespace. */
    function earlierChildAnnotation(argument: Identifier, namespace: TsVariable, parent: ESTree.VariableDeclarator): ESTree.TSType | null {
      const variable = bindingOf(argument);
      const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
      if (definition?.type !== "Variable" || !isModuleConst(definition.node as ESTree.VariableDeclarator)) return null;
      const child = definition.node as ESTree.VariableDeclarator;
      if (child.id.type !== "Identifier" || child.init === null || child.range[0] >= parent.range[0]) return null;
      const annotation = child.id.typeAnnotation?.typeAnnotation;
      if (annotation === undefined || factoryNamespace(child.init) !== namespace || !closedType(annotation, namespace)) return null;
      return annotation;
    }

    function sameTokens(expected: Node, actual: Node): boolean {
      const expectedTokens = source.getTokens(expected);
      const actualTokens = source.getTokens(actual);
      return expectedTokens.length === actualTokens.length && expectedTokens.every((token, index) =>
        token.type === actualTokens[index]?.type && token.value === actualTokens[index]?.value);
    }

    function factoryNamespace(expression: Node): TsVariable | null {
      if (expression.type !== "CallExpression" || expression.callee.type !== "MemberExpression") return null;
      const object = expression.callee.object;
      return object.type === "Identifier" ? bindingOf(object) : factoryNamespace(object);
    }

    /** `const X: z.ZodRecord<K, V> = z.record(k, v)` at module level, both from one Zod namespace and optionally wrapped alike on both sides. */
    function annotatedRecord(node: ESTree.VariableDeclarator) {
      if (!isModuleConst(node) || node.id.type !== "Identifier") return null;
      const outer = node.id.typeAnnotation?.typeAnnotation;
      const namespace = outer?.type === "TSTypeReference" ? namespaceOf(outer) : null;
      let pair: { annotation: ESTree.TSType | undefined; expression: Node | null } | null = { annotation: outer, expression: node.init };
      while (pair !== null && namespace !== null) {
        const { annotation, expression } = pair;
        if (annotation?.type !== "TSTypeReference" || namespaceOf(annotation) !== namespace || expression?.type !== "CallExpression" || expression.callee.type !== "MemberExpression") return null;
        if (typeName(annotation) === "ZodRecord") return recordCall(annotation, expression, expression.callee, namespace);
        pair = unwrapped(annotation, expression, expression.callee, namespace);
      }
      return null;
    }

    /** The record call and its annotation's type arguments, when `ns.record`/`looseRecord`/`partialRecord` matches `ns.ZodRecord<K, V>`. */
    function recordCall(annotation: ESTree.TSTypeReference, call: ESTree.CallExpression, callee: ESTree.MemberExpression, namespace: TsVariable) {
      const factory = getPropertyName(callee);
      if (call.arguments.length !== 2 || callee.object.type !== "Identifier" || factory === null || !RECORD_FACTORIES.has(factory) || bindingOf(callee.object) !== namespace || annotation.typeArguments?.params.length !== 2) return null;
      return { call, factory, namespace, typeArguments: annotation.typeArguments.params };
    }

    /** The wrapped schema and annotation inside `ns.ZodPreprocess<T>` = `ns.preprocess(fn, t)`, or a wrapper type paired with its method call. */
    function unwrapped(annotation: ESTree.TSTypeReference, call: ESTree.CallExpression, callee: ESTree.MemberExpression, namespace: TsVariable) {
      const inner = annotation.typeArguments?.params.length === 1 ? annotation.typeArguments.params[0] : undefined;
      const method = getPropertyName(callee);
      if (inner === undefined || method === null) return null;
      if (method === "preprocess") {
        const preprocess = typeName(annotation) === "ZodPreprocess" && call.arguments.length === 2 && callee.object.type === "Identifier" && bindingOf(callee.object) === namespace;
        return preprocess ? { annotation: inner, expression: call.arguments[1] ?? null } : null;
      }
      return WRAPPER_TYPES.get(method) === typeName(annotation) ? { annotation: inner, expression: callee.object } : null;
    }

    return {
      before(): boolean | void {
        source = context.sourceCode;
        const text = source.text;
        if (!text.includes("zod") || !text.includes("ZodRecord") ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        namespaces = new Set<TsVariable>();
      },
      ImportDeclaration(node: ESTree.ImportDeclaration): void {
        if (node.importKind === "type" || !isZodModule(node.source.value)) return;
        for (const specifier of node.specifiers) {
          if (specifier.type !== "ImportNamespaceSpecifier" && specifier.type !== "ImportDefaultSpecifier" &&
            (specifier.type !== "ImportSpecifier" || specifier.importKind === "type" || importSpecifierName(specifier) !== "z")) continue;
          const binding = bindingOf(specifier.local);
          if (binding !== null) namespaces.add(binding);
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const record = annotatedRecord(node);
        if (record === null) return;
        for (const [index, argument] of record.call.arguments.entries()) {
          const repeated = record.typeArguments[index];
          if (repeated === undefined || inspectChild(argument, repeated, record.namespace, node)) continue;
          if (record.factory === "partialRecord" && index === 1 && repeated.type === "TSTypeReference" &&
            namespaceOf(repeated) === record.namespace && typeName(repeated) === "ZodOptional" &&
            repeated.typeArguments?.params.length === 1 && repeated.typeArguments.params[0] !== undefined) {
            inspectChild(argument, repeated.typeArguments.params[0], record.namespace, node);
          }
        }
      },
    };
  },
});
