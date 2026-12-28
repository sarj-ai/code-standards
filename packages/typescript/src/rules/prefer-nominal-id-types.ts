/**
 * @fileoverview prefer-nominal-id-types — distinguish identifier roles at callable boundaries.
 *
 * Port of the 18.x `prefer-nominal-id-types` rule. The rule is untyped.
 * The original only follows a type alias whose `typeParameters` is
 * `undefined`; Oxlint gives null there, so under Oxlint the original never
 * resolves an alias to its primitive carrier. This port accepts null and
 * undefined, which matches the original under ESLint.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/prefer-nominal-id-types.test.ts
 */

import { defineRule, type Context, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile } from "../utils/paths.js";
import { enclosingFunction, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { existingOverloadBrandFix } from "./_existing-overload-brand-fix.js";
import { identifierRole, rawCarrier, type Carrier } from "./_nominal-id-roles.js";
import { contractUsesEstablishedId, establishedIdBrand } from "./_type-shapes-established-id.js";

const NAME = "prefer-nominal-id-types";

type Boundary = Node & { readonly params: readonly Node[] };
type Identifier = Extract<Node, { type: "Identifier" }>;
interface NamedId {
  readonly role: string;
  readonly identifier: Identifier;
}

function checkBoundary(node: Boundary, context: Context): void {
  const roles = new Map<Carrier, NamedId>();
  let id: Identifier | undefined;
  let established: { readonly node: Identifier; readonly brand: string } | undefined;
  for (const parameter of node.params) {
    const identifier = parameterIdentifier(parameter);
    if (identifier === undefined || !isPresent(identifier.typeAnnotation)) continue;
    if (identifier.name === "id") id = identifier;
    const role = identifierRole(identifier.name);
    if (role === undefined) continue;
    const carrier = rawCarrier(
      identifier.typeAnnotation.typeAnnotation,
      context,
    );
    if (
      carrier === undefined ||
      (/(?:Ids|_ids)$/u.test(identifier.name) && !carrier.endsWith("[]"))
    )
      continue;
    const previous = roles.get(carrier);
    if (previous !== undefined && previous.role !== role) {
      const fix = existingOverloadBrandFix(context.sourceCode, node);
      context.report({
        node: identifier,
        messageId: "preferNominalIds",
        ...(fix !== null && { fix }),
      });
      return;
    }
    roles.set(carrier, { role, identifier });
    established ??= establishedBrandCandidate(identifier, carrier, context);
  }
  if (id !== undefined && roles.size > 0 && forwardsDistinctIds(node, id, roles, context)) {
    context.report({ node: id, messageId: "preferNominalIds" });
    return;
  }
  if (established !== undefined) context.report({
    node: established.node,
    messageId: "useEstablishedId",
    data: { brand: established.brand },
  });
}

function forwardsDistinctIds(node: Boundary, id: Identifier, roles: ReadonlyMap<Carrier, NamedId>, context: Context): boolean {
  const carrier = rawCarrier(id.typeAnnotation?.typeAnnotation, context);
  if (carrier !== "string" && carrier !== "number") return false;
  const other = roles.get(carrier);
  if (other === undefined || !exposesParameters(node, context.sourceCode)) return false;
  const variables = context.sourceCode.getDeclaredVariables(node);
  const reads = (parameter: Identifier) => {
    const variable = variables.find((item) => item.identifiers.some((name) => name === parameter));
    if (variable?.defs.length !== 1 || variable.references.some((ref) => ref.isWrite() && !ref.init)) return [];
    return variable.references.filter((ref) => ref.isRead()).map((ref) => outerExpression(ref.identifier));
  };
  const values = reads(id);
  // Comparisons and symmetric uses can mean both positions take the same kind of ID.
  const [peer, extra] = reads(other.identifier);
  if (peer === undefined || extra !== undefined || defaultsTo(other.identifier, values)) return false;
  return values.some((value) => {
    const field = parentOf(value);
    if (field?.type !== "Property" || field.value !== value) return false;
    const role = scalarFieldRole(getPropertyName(field));
    // A qualified role such as currentGroupId can still be a groupId.
    if (role === undefined || role.endsWith(other.role) || other.role.endsWith(role)) return false;
    const payload = parentOf(field);
    return payload?.type === "ObjectExpression" && directArgumentCall(payload) !== null &&
      enclosingFunction(payload) === node && forwardsPeer(payload, peer, other.role, context.sourceCode);
  });
}

/** Only infer a role when the implementation itself exposes the positional types. */
function exposesParameters(node: Boundary, source: SourceCode): boolean {
  if (node.type === "FunctionDeclaration")
    return node.id !== null && stableFunctionDeclaration(source, node.id) === node;
  if (node.type !== "FunctionExpression" && node.type !== "ArrowFunctionExpression") return false;
  const parent = parentOf(node);
  if (parent?.type === "VariableDeclarator")
    return parent.id.type === "Identifier" && !isPresent(parent.id.typeAnnotation);
  if (parent?.type !== "MethodDefinition") return false;
  const body = parentOf(parent);
  if (body?.type !== "ClassBody" || parentOf(body)?.type !== "ClassDeclaration") return false;
  return !body.body.some((member) =>
    member.type === "MethodDefinition" && member.value.type === "TSEmptyBodyFunctionExpression" &&
    member.static === parent.static && getPropertyName(member) === getPropertyName(parent));
}

function defaultsTo(parameter: Identifier, values: readonly Node[]): boolean {
  const parent = parentOf(parameter);
  return parent?.type === "AssignmentPattern" && values.includes(parent.right);
}

function scalarFieldRole(key: string | null): string | undefined {
  return key === null || /(?:Ids|_ids)$/u.test(key) ? undefined : identifierRole(key);
}

function forwardsPeer(payload: ESTree.ObjectExpression, peer: Node, role: string, source: SourceCode): boolean {
  return payload.properties.some((field) => {
    if (field.type === "Property") return scalarFieldRole(getPropertyName(field)) === role && field.value === peer;
    const call = unwrapExpression(field.argument);
    return call.type === "CallExpression" && call.arguments.length === 1 && call.arguments[0] === peer &&
      call.callee.type === "Identifier" && spreadsRole(call.callee, role, source);
  });
}

function spreadsRole(callee: Identifier, role: string, source: SourceCode): boolean {
  const binding = findVariable(source.getScope(callee), callee.name);
  if (binding?.defs.length !== 1) return false;
  const declaration = binding.defs[0]?.node;
  if (declaration?.type === "ImportSpecifier" && declaration.imported.type === "Identifier")
    return declaration.imported.name.split(/_|(?=[A-Z])/u).some((word) => word.toLowerCase() === role);
  if (declaration?.type !== "FunctionDeclaration" && declaration?.type !== "TSDeclareFunction") return false;
  const result = declaration.returnType?.typeAnnotation;
  return result?.type === "TSTypeLiteral" && result.members.some((member) =>
    member.type === "TSPropertySignature" && !member.computed && member.key.type === "Identifier" &&
    scalarFieldRole(member.key.name) === role);
}

function establishedBrandCandidate(identifier: Identifier, carrier: Carrier, context: Context) {
  const brand = establishedIdBrand(identifier, identifier.name, carrier, context);
  if (brand === undefined || !contractUsesEstablishedId(identifier, identifier.name, brand, context.sourceCode)) return undefined;
  return { node: identifier, brand };
}

function parameterIdentifier(parameter: Node): Identifier | undefined {
  if (parameter.type === "Identifier") return parameter;
  if (
    parameter.type === "AssignmentPattern" &&
    parameter.left.type === "Identifier"
  )
    return parameter.left;
  if (parameter.type === "TSParameterProperty")
    return parameterIdentifier(parameter.parameter);
  return undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description:
        "Distinguish identifier roles sharing primitive types at callable boundaries.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      useEstablishedId: "Use the existing {{brand}} type for this identifier parameter.",
      preferNominalIds:
        "Distinct identifier roles share an interchangeable primitive type. Use distinct branded identifier types at this callable boundary.",
    },
  },
  createOnce(context) {
    const check = (node: Boundary): void => checkBoundary(node, context);
    return {
      before() {
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      ArrowFunctionExpression: check,
      FunctionDeclaration: check,
      FunctionExpression: check,
      TSDeclareFunction: check,
      TSEmptyBodyFunctionExpression: check,
      TSCallSignatureDeclaration: check,
      TSConstructSignatureDeclaration: check,
      TSConstructorType: check,
      TSFunctionType: check,
      TSMethodSignature: check,
    };
  },
});
