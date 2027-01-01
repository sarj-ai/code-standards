/** @fileoverview _fastify — recognise Fastify instances from imports, type annotations and inline plugins. */

import type { ESTree, Node, SourceCode } from "../types.js";
import {
  directArgumentCall,
  outerExpression,
  unwrapExpression,
} from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import {
  stableConstInitializer,
  stableValueBinding,
} from "../utils/stable-value-binding.js";
import { findVariable, staticPropertyName } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";
import { isImportedCall } from "./_import-binding.js";

const FASTIFY = "fastify";
const FASTIFY_MODULES: ReadonlySet<string> = new Set([FASTIFY]);
const FACTORY_NAMES: ReadonlySet<string> = new Set(["default", "fastify"]);

export function importsFastify(source: SourceCode): boolean {
  return source.ast.body.some(
    (node) =>
      node.type === "ImportDeclaration" && node.source.value === FASTIFY,
  );
}

export function isFastifyFactoryCall(
  call: ESTree.CallExpression,
  source: SourceCode,
): boolean {
  return isImportedCall(source, call, FACTORY_NAMES, FASTIFY_MODULES);
}

/** Whether `input` is a Fastify instance: a factory result, a `FastifyInstance` or an inline plugin's scope. */
export function isFastifyReceiver(input: Node, source: SourceCode): boolean {
  const value = unwrapExpression(input);
  if (value.type === "CallExpression")
    return isFastifyFactoryCall(value, source);
  if (value.type !== "Identifier") return false;

  const binding = findVariable(source.getScope(value), value.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (
    binding === null ||
    definition?.name.type !== "Identifier" ||
    !stableValueBinding(binding)
  )
    return false;
  if (
    isFastifyInstanceType(
      definition.name.typeAnnotation?.typeAnnotation,
      source,
    )
  )
    return true;
  if (definition.type === "Variable") {
    const initializer = stableConstInitializer(source, value);
    return initializer !== null && isFastifyReceiver(initializer.value, source);
  }
  if (definition.type !== "Parameter") return false;
  const plugin = definition.node;
  if (
    (plugin.type !== "ArrowFunctionExpression" &&
      plugin.type !== "FunctionExpression") ||
    plugin.params[0] !== definition.name
  )
    return false;
  const call = directArgumentCall(plugin);
  if (call === null || call.arguments[0] !== outerExpression(plugin))
    return false;
  const member = unwrapExpression(call.callee);
  return (
    member.type === "MemberExpression" &&
    staticPropertyName(member, source) === "register" &&
    isFastifyReceiver(member.object, source)
  );
}

function isFastifyInstanceType(
  type: Node | undefined,
  source: SourceCode,
): boolean {
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier")
    return false;
  const imported = typeBinding(source, type.typeName);
  const definition = imported?.defs.length === 1 ? imported.defs[0] : undefined;
  return (
    definition?.type === "ImportBinding" &&
    definition.node.type === "ImportSpecifier" &&
    definition.parent?.type === "ImportDeclaration" &&
    definition.parent.source.value === FASTIFY &&
    importSpecifierName(definition.node) === "FastifyInstance"
  );
}
