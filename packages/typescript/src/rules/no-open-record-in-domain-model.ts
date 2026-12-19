/**
 * @fileoverview no-open-record-in-domain-model — Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachAstChild, parentOf, type VisitorKeys } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";

const NAME = "no-open-record-in-domain-model";
const DESCRIPTION =
  "Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.";
const EXEMPT_HELPER_ALIAS_PATTERN =
  /^(?:JsonObject|JsonRecord|JsonMap|JsonSchema|JSONSchema|MetadataBag|[A-Z][A-Za-z0-9]*Metadata(?:Bag)?)$/u;
const OPEN_VALUE_KEYWORD_RE = /\b(?:unknown|any)\b/u;
const INDEX_SIGNATURE_COLON_RE = /\]\s*:/u;

type FunctionLikeContract = ESTree.ArrowFunctionExpression | ESTree.Function;

function isExported(node: Node): boolean {
  const parent = parentOf(node);
  return parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration";
}

function reportOpenRecords(
  node: Node | null | undefined,
  visitorKeys: VisitorKeys,
  report: (hit: Node) => void,
): void {
  if (node === null || node === undefined) return;
  if (isOpenBagNode(node)) {
    report(node);
    return;
  }
  forEachAstChild(node, visitorKeys, (child) => {
    reportOpenRecords(child, visitorKeys, report);
  });
}

function isUnknownRecordTypeGuard(node: FunctionLikeContract): boolean {
  const returnAnnotation = node.returnType?.typeAnnotation;
  if (
    returnAnnotation?.type !== "TSTypePredicate" ||
    returnAnnotation.asserts ||
    returnAnnotation.parameterName.type !== "Identifier" ||
    !isReadonlyWrappedOpenBag(returnAnnotation.typeAnnotation?.typeAnnotation)
  ) {
    return false;
  }
  const guardedName = returnAnnotation.parameterName.name;
  for (const param of node.params) {
    const target = param.type === "AssignmentPattern" ? param.left : param;
    if (target.type === "Identifier" && target.name === guardedName) {
      return target.typeAnnotation?.typeAnnotation.type === "TSUnknownKeyword";
    }
  }
  return false;
}

function isUnknownRecordNarrower(node: FunctionLikeContract): boolean {
  const [param, extra] = node.params;
  if (param === undefined || extra !== undefined) return false;
  const target = param.type === "AssignmentPattern" ? param.left : param;
  if (target.type !== "Identifier" || target.typeAnnotation?.typeAnnotation.type !== "TSUnknownKeyword") {
    return false;
  }
  const returnAnnotation = node.returnType?.typeAnnotation;
  if (returnAnnotation?.type !== "TSUnionType" || returnAnnotation.types.length < 2) {
    return false;
  }
  let hasOpenUnknownBag = false;
  let hasNullishBranch = false;
  for (const branch of returnAnnotation.types) {
    if (branch.type === "TSNullKeyword" || branch.type === "TSUndefinedKeyword") {
      hasNullishBranch = true;
    } else if (!hasOpenUnknownBag && isReadonlyWrappedUnknownRecord(branch)) {
      hasOpenUnknownBag = true;
    } else {
      return false;
    }
  }
  return hasOpenUnknownBag && hasNullishBranch;
}

function isReadonlyWrappedUnknownRecord(typeNode: ESTree.TSType | undefined): boolean {
  if (typeNode === undefined) return false;
  if (isOpenUnknownBagNode(typeNode)) return true;
  if (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    typeNode.typeName.name === "Readonly"
  ) {
    const [only, extra] = typeNode.typeArguments?.params ?? [];
    return only !== undefined && extra === undefined && isOpenUnknownBagNode(only);
  }
  return false;
}

function isOpenUnknownBagNode(node: Node): boolean {
  if (node.type === "TSTypeReference") {
    if (node.typeName.type !== "Identifier" || node.typeName.name !== "Record") return false;
    const params = node.typeArguments?.params;
    return params?.length === 2 && params[0]?.type === "TSStringKeyword" && params[1]?.type === "TSUnknownKeyword";
  }
  if (node.type === "TSTypeLiteral") {
    return (
      node.members.length > 0 &&
      node.members.every(
        (m) =>
          m.type === "TSIndexSignature" &&
          m.parameters[0]?.typeAnnotation?.typeAnnotation.type === "TSStringKeyword" &&
          m.typeAnnotation?.typeAnnotation.type === "TSUnknownKeyword",
      )
    );
  }
  return false;
}

function isReadonlyWrappedOpenBag(typeNode: ESTree.TSType | undefined): boolean {
  if (typeNode === undefined) return false;
  if (isOpenBagNode(typeNode)) return true;
  if (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    typeNode.typeName.name === "Readonly"
  ) {
    const params = typeNode.typeArguments?.params;
    return params?.length === 1 && params[0] !== undefined && isOpenBagNode(params[0]);
  }
  return false;
}

function isOpenBagNode(node: Node): boolean {
  if (node.type === "TSTypeReference") return isOpenRecordTypeArgs(node.typeName, node.typeArguments);
  if (node.type === "TSInterfaceHeritage") return isOpenRecordTypeArgs(node.expression, node.typeArguments);
  if (node.type === "TSTypeLiteral") return node.members.length > 0 && node.members.every(isOpenIndexSignature);
  if (node.type === "TSInterfaceBody") return node.body.length > 0 && node.body.every(isOpenIndexSignature);
  if (node.type === "TSIndexSignature") return isOpenIndexSignature(node);
  return false;
}

function isOpenRecordTypeArgs(
  target: Node,
  typeArguments: ESTree.TSTypeParameterInstantiation | null | undefined,
): boolean {
  if (target.type !== "Identifier" || target.name !== "Record") return false;
  const params = typeArguments?.params;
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

function isOpenValueType(typeNode: ESTree.TSType | undefined): boolean {
  return typeNode?.type === "TSUnknownKeyword" || typeNode?.type === "TSAnyKeyword";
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
      reportOpenRecords(node, context.sourceCode.visitorKeys, (hit) => {
        context.report({ node: hit, messageId: "openRecordInDomainModel" });
      });
    }

    function checkFunctionContract(node: FunctionLikeContract): void {
      for (const param of node.params) {
        const target = param.type === "AssignmentPattern" ? param.left : param;
        if ("typeAnnotation" in target && target.typeAnnotation !== null && target.typeAnnotation !== undefined) {
          reportIn(target.typeAnnotation);
        }
      }
      if (
        node.returnType !== null &&
        node.returnType !== undefined &&
        !isUnknownRecordTypeGuard(node) &&
        !isUnknownRecordNarrower(node)
      ) {
        reportIn(node.returnType);
      }
    }

    return {
      before() {
        if (isTestFile(context) || isScriptFile(context) || isGeneratedFile(context)) return false;
        const text = context.sourceCode.text;
        if (
          !OPEN_VALUE_KEYWORD_RE.test(text) ||
          (!text.includes("Record") && !INDEX_SIGNATURE_COLON_RE.test(text))
        ) {
          return false;
        }
        return !isGeneratedFile(context, text);
      },
      TSInterfaceDeclaration(node) {
        if (node.declare || !isExported(node)) return;
        for (const heritage of node.extends) reportIn(heritage);
        reportIn(node.body);
      },
      TSTypeAliasDeclaration(node) {
        if (node.declare || !isExported(node) || EXEMPT_HELPER_ALIAS_PATTERN.test(node.id.name)) return;
        reportIn(node.typeAnnotation);
      },
      FunctionDeclaration(node) {
        if (node.declare || !isExported(node)) return;
        checkFunctionContract(node);
      },
      TSDeclareFunction(node) {
        if (node.declare || !isExported(node)) return;
        checkFunctionContract(node);
      },
      VariableDeclaration(node) {
        if (node.declare || !isExported(node)) return;
        for (const declarator of node.declarations) {
          if (
            declarator.init?.type !== "ArrowFunctionExpression" &&
            declarator.init?.type !== "FunctionExpression"
          ) {
            continue;
          }
          if (
            "typeAnnotation" in declarator.id &&
            declarator.id.typeAnnotation !== null &&
            declarator.id.typeAnnotation !== undefined
          ) {
            reportIn(declarator.id.typeAnnotation);
          }
          checkFunctionContract(declarator.init);
        }
      },
      ArrowFunctionExpression(node) {
        if (parentOf(node)?.type === "ExportDefaultDeclaration") {
          checkFunctionContract(node);
        }
      },
      FunctionExpression(node) {
        if (parentOf(node)?.type === "ExportDefaultDeclaration") {
          checkFunctionContract(node);
        }
      },
    };
  },
});
