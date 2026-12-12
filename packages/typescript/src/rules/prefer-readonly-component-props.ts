/**
 * @fileoverview prefer-readonly-component-props — Require readonly properties on exported React component prop contracts.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "prefer-readonly-component-props";
const DESCRIPTION = "Require readonly properties on exported React component prop contracts.";
const PROPS_NAME_PATTERN = /^(?:[A-Z][A-Za-z0-9]*)?Props$/u;
const PASCAL_CASE_PATTERN = /^[A-Z][A-Za-z0-9]*$/u;

type PropsDeclaration = ESTree.TSInterfaceDeclaration | ESTree.TSTypeAliasDeclaration;

function isExported(node: Node): boolean {
  const parent = parentOf(node);
  return parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration";
}

function isReadonlyWrapped(typeNode: ESTree.TSType): boolean {
  return (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    typeNode.typeName.name === "Readonly"
  );
}

function containsJsx(node: Node | null | undefined, seen = new Set<Node>()): boolean {
  if (node === null || node === undefined || seen.has(node)) return false;
  seen.add(node);
  if (node.type === "JSXElement" || node.type === "JSXFragment") return true;
  for (const [key, value] of Object.entries(node)) {
    if (key === "parent" || value === null || value === undefined) continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (typeof item === "object" && item !== null && "type" in item && containsJsx(item as Node, seen)) {
          return true;
        }
      }
    } else if (typeof value === "object" && "type" in value && containsJsx(value as Node, seen)) {
      return true;
    }
  }
  return false;
}

function componentPropTypeNames(param: ESTree.ParamPattern | undefined): readonly string[] {
  if (param === undefined) return [];
  const target = param.type === "AssignmentPattern" ? param.left : param;
  const typeNode =
    target.type === "Identifier" || target.type === "ObjectPattern"
      ? target.typeAnnotation?.typeAnnotation
      : undefined;
  if (typeNode === undefined || isReadonlyWrapped(typeNode)) return [];
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    return [typeNode.typeName.name];
  }
  return [];
}

function membersOf(node: PropsDeclaration): readonly ESTree.TSSignature[] | null {
  if (node.declare) return null;
  if (node.type === "TSInterfaceDeclaration") return node.body.body;
  if (isReadonlyWrapped(node.typeAnnotation)) return null;
  if (node.typeAnnotation.type === "TSTypeLiteral") return node.typeAnnotation.members;
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      mutableComponentProp:
        "Mark React component prop `{{name}}` as `readonly` (or wrap the props type in `Readonly<...>`) so props remain immutable.",
    },
  },
  createOnce(context) {
    const declarations = new Map<string, PropsDeclaration>();
    const componentParamTypes = new Set<string>();
    const reported = new Set<ESTree.TSPropertySignature>();

    function reportMutableMembers(members: readonly ESTree.TSSignature[]): void {
      for (const member of members) {
        if (member.type !== "TSPropertySignature" || member.readonly || member.computed || reported.has(member)) {
          continue;
        }
        reported.add(member);
        const name = member.key.type === "Identifier" ? member.key.name : context.sourceCode.getText(member.key);
        context.report({
          node: member,
          messageId: "mutableComponentProp",
          data: { name },
          fix: (fixer) => fixer.insertTextBefore(member.key, "readonly "),
        });
      }
    }

    function inspectComponent(
      name: string | undefined,
      params: readonly ESTree.ParamPattern[],
      body: Node | null | undefined,
    ): void {
      if (name === undefined || !PASCAL_CASE_PATTERN.test(name) || !containsJsx(body)) return;
      const firstParam = params[0];
      if (firstParam === undefined) return;
      const target = firstParam.type === "AssignmentPattern" ? firstParam.left : firstParam;
      const typeNode =
        target.type === "Identifier" || target.type === "ObjectPattern"
          ? target.typeAnnotation?.typeAnnotation
          : undefined;
      if (typeNode?.type === "TSTypeLiteral") {
        reportMutableMembers(typeNode.members);
        return;
      }
      for (const refName of componentPropTypeNames(firstParam)) componentParamTypes.add(refName);
    }

    return {
      before() {
        declarations.clear();
        componentParamTypes.clear();
        reported.clear();
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      TSInterfaceDeclaration(node) {
        declarations.set(node.id.name, node);
      },
      TSTypeAliasDeclaration(node) {
        declarations.set(node.id.name, node);
      },
      FunctionDeclaration(node) {
        inspectComponent(node.id?.name, node.params, node.body);
      },
      VariableDeclarator(node) {
        if (node.id.type !== "Identifier") return;
        if (node.init?.type === "ArrowFunctionExpression" || node.init?.type === "FunctionExpression") {
          inspectComponent(node.id.name, node.init.params, node.init.body);
        }
      },
      "Program:exit"() {
        for (const [name, decl] of declarations) {
          const isExportedProps = isExported(decl) && PROPS_NAME_PATTERN.test(name);
          if (!isExportedProps && !componentParamTypes.has(name)) continue;
          const members = membersOf(decl);
          if (members !== null) reportMutableMembers(members);
        }
      },
    };
  },
});
