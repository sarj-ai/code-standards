/**
 * @fileoverview no-open-record-in-domain-model — Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-open-record-in-domain-model";
const DESCRIPTION =
  "Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.";
const EXEMPT_HELPER_ALIAS_PATTERN = /^(?:JsonObject|JsonRecord|JsonMap|MetadataBag|[A-Z][A-Za-z0-9]*Metadata(?:Bag)?)$/u;

function isExported(node: Node): boolean {
  const parent = parentOf(node);
  return parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration";
}

function collectOpenRecords(node: Node | null | undefined, found: Node[], seen = new Set<Node>()): void {
  if (node === null || node === undefined || seen.has(node)) return;
  seen.add(node);
  if (isOpenBagNode(node)) {
    found.push(node);
    return;
  }
  for (const child of childNodes(node)) collectOpenRecords(child, found, seen);
}

function childNodes(node: Node): Node[] {
  const result: Node[] = [];
  for (const [key, value] of Object.entries(node)) {
    if (key === "parent" || value === null || value === undefined || typeof value !== "object") continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (typeof item === "object" && item !== null && "type" in item) result.push(item as Node);
      }
    } else if ("type" in value) {
      result.push(value as Node);
    }
  }
  return result;
}

function isOpenBagNode(node: Node): boolean {
  if (node.type === "TSTypeReference") return isOpenRecordReference(node);
  if (node.type === "TSTypeLiteral") return node.members.length > 0 && node.members.every(isOpenIndexSignature);
  if (node.type === "TSInterfaceBody") return node.body.length > 0 && node.body.every(isOpenIndexSignature);
  return false;
}

function isOpenValueType(typeNode: ESTree.TSType | undefined): boolean {
  return typeNode?.type === "TSUnknownKeyword" || typeNode?.type === "TSAnyKeyword";
}

function isOpenRecordReference(node: ESTree.TSTypeReference): boolean {
  if (node.typeName.type !== "Identifier" || node.typeName.name !== "Record") return false;
  const params = node.typeArguments?.params;
  return params?.length === 2 && params[0]?.type === "TSStringKeyword" && isOpenValueType(params[1]);
}

function isOpenIndexSignature(member: ESTree.TSSignature): boolean {
  if (member.type !== "TSIndexSignature") return false;
  const param = member.parameters[0];
  return (
    param?.typeAnnotation?.typeAnnotation.type === "TSStringKeyword" &&
    isOpenValueType(member.typeAnnotation?.typeAnnotation)
  );
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      openRecordInDomainModel:
        "Avoid open `Record<string, unknown>` / `{ [key: string]: unknown }` in exported domain contracts; define an explicit interface, Zod schema, or named `JsonObject` metadata helper.",
    },
  },
  createOnce(context) {
    function reportIn(node: Node): void {
      const hits: Node[] = [];
      collectOpenRecords(node, hits);
      for (const hit of hits) {
        context.report({ node: hit, messageId: "openRecordInDomainModel" });
      }
    }

    return {
      before() {
        const filename = context.filename.replaceAll("\\", "/");
        if (filename.endsWith(".d.ts") || filename.endsWith(".d.mts") || filename.endsWith(".d.cts")) return false;
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      TSInterfaceDeclaration(node) {
        if (node.declare || !isExported(node)) return;
        reportIn(node.body);
      },
      TSTypeAliasDeclaration(node) {
        if (node.declare || !isExported(node) || EXEMPT_HELPER_ALIAS_PATTERN.test(node.id.name)) return;
        reportIn(node.typeAnnotation);
      },
      FunctionDeclaration(node) {
        if (node.declare || !isExported(node)) return;
        for (const param of node.params) {
          const target = param.type === "AssignmentPattern" ? param.left : param;
          if ("typeAnnotation" in target && target.typeAnnotation !== null && target.typeAnnotation !== undefined) {
            reportIn(target.typeAnnotation);
          }
        }
        if (node.returnType !== null && node.returnType !== undefined) {
          reportIn(node.returnType);
        }
      },
    };
  },
});
