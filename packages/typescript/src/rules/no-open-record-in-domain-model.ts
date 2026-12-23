/**
 * @fileoverview no-open-record-in-domain-model — Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.
 */

import { defineRule, type ESTree, type Node, type Scope, type SourceCode } from "../types.js";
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

interface ModuleTypes {
  /** Names exported apart from their declaration: `export { Order }`, `export default Order`. */
  readonly exportedNames: ReadonlySet<string>;
  /** Unexported aliases that only rename an open record, by name. */
  readonly openAliases: ReadonlyMap<string, ESTree.TSTypeAliasDeclaration>;
  readonly scopeAt: (node: Node) => Scope;
}

function moduleTypes(sourceCode: SourceCode): ModuleTypes {
  const exportedNames = new Set<string>();
  const openAliases = new Map<string, ESTree.TSTypeAliasDeclaration>();
  for (const statement of sourceCode.ast.body) {
    if (statement.type === "ExportNamedDeclaration" && statement.source === null) {
      for (const { local } of statement.specifiers) {
        if (local.type === "Identifier") exportedNames.add(local.name);
      }
    } else if (statement.type === "ExportDefaultDeclaration" && statement.declaration.type === "Identifier") {
      exportedNames.add(statement.declaration.name);
    } else if (
      statement.type === "TSTypeAliasDeclaration" &&
      !EXEMPT_HELPER_ALIAS_PATTERN.test(statement.id.name) &&
      isReadonlyWrappedOpenBag(statement.typeAnnotation)
    ) {
      openAliases.set(statement.id.name, statement);
    }
  }
  for (const name of exportedNames) openAliases.delete(name);
  return { exportedNames, openAliases, scopeAt: (node) => sourceCode.getScope(node) };
}

function referencedAlias(node: Node, types: ModuleTypes): ESTree.TSTypeAliasDeclaration | undefined {
  let name: Node;
  if (node.type === "TSTypeReference") name = node.typeName;
  else if (node.type === "TSInterfaceHeritage") name = node.expression;
  else return undefined;
  const alias = name.type === "Identifier" ? types.openAliases.get(name.name) : undefined;
  if (alias === undefined) return undefined;
  // A type parameter, `infer` name or namespace member can shadow the alias.
  for (let scope: Scope | null = types.scopeAt(node); scope !== null; scope = scope.upper) {
    const variable = scope.set.get(alias.id.name);
    if (variable !== undefined) return variable.defs.some((def) => def.node === alias) ? alias : undefined;
  }
  return undefined;
}

function reportOpenRecords(
  node: Node | null | undefined,
  visitorKeys: VisitorKeys,
  report: (candidate: Node) => boolean,
): void {
  if (node === null || node === undefined || report(node)) return;
  forEachAstChild(node, visitorKeys, (child) => {
    reportOpenRecords(child, visitorKeys, report);
  });
}

function isUnknownRecordTypeGuard(node: FunctionLikeContract, types: ModuleTypes): boolean {
  const returnAnnotation = node.returnType?.typeAnnotation;
  if (
    returnAnnotation?.type !== "TSTypePredicate" ||
    returnAnnotation.asserts ||
    returnAnnotation.parameterName.type !== "Identifier" ||
    returnAnnotation.typeAnnotation === null ||
    !isReadonlyWrappedOpenBag(withoutAlias(returnAnnotation.typeAnnotation.typeAnnotation, types))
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

function withoutAlias(typeNode: ESTree.TSType, types: ModuleTypes): ESTree.TSType {
  return referencedAlias(typeNode, types)?.typeAnnotation ?? typeNode;
}

function isUnknownRecordNarrower(node: FunctionLikeContract, types: ModuleTypes): boolean {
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
    } else if (!hasOpenUnknownBag && isReadonlyWrappedUnknownRecord(withoutAlias(branch, types))) {
      hasOpenUnknownBag = true;
    } else {
      return false;
    }
  }
  return hasOpenUnknownBag && hasNullishBranch;
}

/** `override` members are skipped because the base class owns their contract. */
function isPublicOwnMember(member: ESTree.MethodDefinition | ESTree.PropertyDefinition): boolean {
  return (
    member.key.type !== "PrivateIdentifier" &&
    member.accessibility !== "private" &&
    member.accessibility !== "protected" &&
    !member.override
  );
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
      openAliasInDomainModel:
        "`{{alias}}` only renames an open record and appears in an exported contract; define an explicit interface or Zod schema, or name it `JsonObject` if it holds arbitrary JSON.",
    },
  },
  createOnce(context) {
    let types: ModuleTypes;
    const reportedAliases = new Set<Node>();

    function isExported(node: Node, id: Node | null | undefined): boolean {
      const parent = parentOf(node);
      return (
        parent?.type === "ExportNamedDeclaration" ||
        parent?.type === "ExportDefaultDeclaration" ||
        (parent?.type === "Program" && id?.type === "Identifier" && types.exportedNames.has(id.name))
      );
    }

    function reportIn(node: Node): void {
      reportOpenRecords(node, context.sourceCode.visitorKeys, (candidate) => {
        if (isOpenBagNode(candidate)) {
          context.report({ node: candidate, messageId: "openRecordInDomainModel" });
          return true;
        }
        const alias = referencedAlias(candidate, types);
        if (alias === undefined) return false;
        if (!reportedAliases.has(alias)) {
          reportedAliases.add(alias);
          context.report({ node: alias.typeAnnotation, messageId: "openAliasInDomainModel", data: { alias: alias.id.name } });
        }
        return true;
      });
    }

    function checkFunctionContract(node: FunctionLikeContract): void {
      for (const param of node.params) {
        const declared = param.type === "TSParameterProperty" ? param.parameter : param;
        const target = declared.type === "AssignmentPattern" ? declared.left : declared;
        if ("typeAnnotation" in target && target.typeAnnotation !== null && target.typeAnnotation !== undefined) {
          reportIn(target.typeAnnotation);
        }
      }
      if (
        node.returnType !== null &&
        node.returnType !== undefined &&
        !isUnknownRecordTypeGuard(node, types) &&
        !isUnknownRecordNarrower(node, types)
      ) {
        reportIn(node.returnType);
      }
    }

    function checkPropertyContract({ typeAnnotation, value }: ESTree.PropertyDefinition): void {
      if (typeAnnotation) reportIn(typeAnnotation);
      if (value?.type === "ArrowFunctionExpression" || value?.type === "FunctionExpression") {
        checkFunctionContract(value);
      }
    }

    return {
      before() {
        if (isTestFile(context) || isScriptFile(context) || isGeneratedFile(context)) return false;
        const text = context.sourceCode.text;
        if (
          !OPEN_VALUE_KEYWORD_RE.test(text) ||
          (!text.includes("Record") && !INDEX_SIGNATURE_COLON_RE.test(text)) ||
          isGeneratedFile(context, text)
        ) {
          return false;
        }
        types = moduleTypes(context.sourceCode);
        reportedAliases.clear();
        return true;
      },
      TSInterfaceDeclaration(node) {
        if (node.declare || !isExported(node, node.id)) return;
        for (const heritage of node.extends) reportIn(heritage);
        reportIn(node.body);
      },
      TSTypeAliasDeclaration(node) {
        if (node.declare || !isExported(node, node.id) || EXEMPT_HELPER_ALIAS_PATTERN.test(node.id.name)) return;
        reportIn(node.typeAnnotation);
      },
      FunctionDeclaration(node) {
        if (node.declare || !isExported(node, node.id)) return;
        checkFunctionContract(node);
      },
      TSDeclareFunction(node) {
        if (node.declare || !isExported(node, node.id)) return;
        checkFunctionContract(node);
      },
      VariableDeclaration(node) {
        if (node.declare) return;
        for (const declarator of node.declarations) {
          if (
            !isExported(node, declarator.id) ||
            (declarator.init?.type !== "ArrowFunctionExpression" &&
              declarator.init?.type !== "FunctionExpression")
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
      ClassDeclaration(node) {
        // An implemented interface owns the contract, as a base class does for `override`.
        if (node.declare || (node.implements?.length ?? 0) > 0 || !isExported(node, node.id)) return;
        for (const member of node.body.body) {
          if (member.type === "MethodDefinition" || member.type === "TSAbstractMethodDefinition") {
            if (isPublicOwnMember(member)) checkFunctionContract(member.value);
          } else if (member.type === "PropertyDefinition" || member.type === "TSAbstractPropertyDefinition") {
            if (isPublicOwnMember(member)) checkPropertyContract(member);
          }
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
