/**
 * @fileoverview no-raw-env — a raw `process.env` read is untyped and unvalidated, so a missing variable surfaces as `undefined` in business logic.
 *
 * Follow each boundary input to its parser. Raw aliases must not escape
 * alongside the shared parsed settings object.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-raw-env.test.ts
 */

import {
  defineRule,
  tsReference,
  type ESTree,
  type Identifier,
  type Node,
  type SourceCode,
  type TsReference,
  type TsVariable,
} from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isScriptFile, isTestFile } from "../utils/paths.js";
import { stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

/** Build / test / tooling config: `vite.config.ts`, `vitest.config.mts`, `playwright.config.ts`. */
const CONFIG_FILE_RE = /(^|[\\/])[\w.-]+\.config\.[cm]?[jt]sx?$/;

/** Any proven parse validates here; elsewhere only a module-scope startup parse or an environment loader does. */
const ENV_BOUNDARY_FILE_RE =
  /(^|[\\/])(?:env|settings|client-env|server-env|client-settings|server-settings)\.[cm]?[jt]sx?$/;

const PROCESS_MODULES: readonly string[] = ["node:process", "process"];
const PROCESS_IMPORT_SPECIFIERS: readonly string[] = [
  "ImportDefaultSpecifier",
  "ImportNamespaceSpecifier",
];

// Build-time constants that bundlers (webpack/Vite) statically replace — exempt.
const BUILD_TIME_CONSTANTS: ReadonlySet<string> = new Set([
  "NODE_ENV",
  "MODE",
  "DEV",
  "PROD",
  "SSR",
]);

const PLATFORM_MARKERS: ReadonlySet<string> = new Set([
  "NEXT_RUNTIME",
  "VERCEL",
  "VERCEL_ENV",
  "CI",
]);

/** Resolve the actual native process rather than a same-named injected object. */
function isNativeProcess(node: Node, sourceCode: SourceCode): boolean {
  const receiver = unwrapExpression(node);
  if (receiver.type !== "Identifier") return false;
  const binding = findVariable(sourceCode.getScope(receiver), receiver.name);
  if (binding === null || binding.defs.length === 0) return receiver.name === "process";
  return binding.defs.every((definition) => {
    const parent = definition.parent;
    return (
      definition.type === "ImportBinding" &&
      parent?.type === "ImportDeclaration" &&
      parent.importKind !== "type" &&
      PROCESS_MODULES.includes(parent.source.value) &&
      PROCESS_IMPORT_SPECIFIERS.includes(definition.node.type)
    );
  });
}

/** True for the `process.env` member node (dotted or as the base of `process.env[key]`). */
function isProcessEnv(node: ESTree.MemberExpression, sourceCode: SourceCode): boolean {
  return getPropertyName(node) === "env" && isNativeProcess(node.object, sourceCode);
}

/** True for the `import.meta.env` member node (dotted or as the base of `import.meta.env[key]`). */
function isImportMetaEnv(node: ESTree.MemberExpression): boolean {
  return (
    getPropertyName(node) === "env" &&
    node.object.type === "MetaProperty" &&
    node.object.meta.name === "import" &&
    node.object.property.name === "meta"
  );
}

/** Match named bundler constants and host-owned platform markers. */
function isExemptVariableAccess(node: Node): boolean {
  const parent = parentOf(node);
  if (parent?.type !== "MemberExpression" || parent.object !== node) return false;
  const name = getPropertyName(parent);
  return name !== null && (BUILD_TIME_CONSTANTS.has(name) || PLATFORM_MARKERS.has(name));
}

/** Match assignment and deletion targets, which do not read configuration. */
function isWriteTarget(node: Node): boolean {
  const direct = parentOf(node);
  const access = direct?.type === "MemberExpression" && direct.object === node ? direct : node;
  const parent = parentOf(access);
  if (parent?.type === "AssignmentExpression") {
    return parent.left === access;
  }
  if (parent?.type === "UnaryExpression") {
    return parent.operator === "delete";
  }
  return false;
}

/** Match whole-environment pass-through such as `{ ...process.env }`. */
function isWholeEnvSpread(node: Node): boolean {
  const parent = parentOf(node);
  return parent?.type === "SpreadElement" && parent.argument === node;
}

/** Own the shared visit counter and whether only a module-scope startup parse validates. */
interface ValidationFlow {
  readonly charge: () => number;
  readonly startupOnly: boolean;
}

function createValidationFlow(startupOnly = false): ValidationFlow {
  let remaining = 512;
  return { charge: () => remaining--, startupOnly };
}

function reachesValidation(
  node: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable> = new Set(),
  depth = 0,
  flow = createValidationFlow(),
): boolean {
  // Complex flows are deliberately unreported, rather than guessed invalid.
  if (depth >= 24 || flow.charge() <= 0) return true;
  const parent = parentOf(node);
  if (parent === null) return false;
  switch (parent.type) {
    case "CallExpression": {
      const identity = isClosedIdentityAdapter(parent, sourceCode);
      return (
        parent.arguments.some((argument) => argument === node) &&
        ((!identity &&
          isValidationCall(parent, sourceCode) &&
          (!flow.startupOnly || initializesModuleConstant(parent))) ||
          ((identity ||
            isScalarCoercion(parent, sourceCode) ||
            (isNativeJsonParse(parent, sourceCode) && parent.arguments.length === 1)) &&
            reachesValidation(parent, sourceCode, seen, depth + 1, flow)))
      );
    }
    case "VariableDeclarator":
      return parent.init === node && validatedAlias(parent, sourceCode, seen, depth, flow);
    case "AssignmentPattern":
      return parent.right === node && loaderParsesEnvironment(parent, sourceCode);
    case "MemberExpression":
      return (
        parent.object === node && reachesValidation(parent, sourceCode, seen, depth + 1, flow)
      );
    case "Property":
      return (
        parent.value === node &&
        parent.kind === "init" &&
        !parent.method &&
        reachesValidation(parent, sourceCode, seen, depth + 1, flow)
      );
    case "ConditionalExpression":
      return parent.test !== node && reachesValidation(parent, sourceCode, seen, depth + 1, flow);
    case "LogicalExpression":
      return (
        !(parent.operator === "&&" && parent.left === node) &&
        reachesValidation(parent, sourceCode, seen, depth + 1, flow)
      );
    case "ReturnStatement":
      return helperResultValidated(parent, sourceCode, seen, depth, flow);
    case "ArrowFunctionExpression":
      return (
        parent.body === node && helperResultValidated(parent, sourceCode, seen, depth, flow)
      );
    case "ObjectExpression":
    case "ArrayExpression":
    case "SpreadElement":
    case "BinaryExpression":
    case "TemplateLiteral":
    case "TSAsExpression":
    case "TSNonNullExpression":
    case "TSSatisfiesExpression":
    case "TSTypeAssertion":
      return reachesValidation(parent, sourceCode, seen, depth + 1, flow);
    default:
      return false;
  }
}

/** A startup settings object is a parse result held by a module-scope const. */
function initializesModuleConstant(node: ESTree.CallExpression): boolean {
  let value = outerExpression(node);
  let parent = parentOf(value);
  if (parent?.type === "AwaitExpression") {
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  const declaration =
    parent?.type === "VariableDeclarator" && parent.init === value ? parentOf(parent) : null;
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const owner = parentOf(declaration);
  return (
    owner?.type === "Program" ||
    (owner?.type === "ExportNamedDeclaration" && parentOf(owner)?.type === "Program")
  );
}

const FUNCTION_TYPES: ReadonlySet<string> = new Set([
  "FunctionDeclaration",
  "FunctionExpression",
  "ArrowFunctionExpression",
]);

/** A module-level loader takes the whole environment as its only input and hands it, whole, to a parser. */
function loaderParsesEnvironment(
  pattern: Extract<Node, { type: "AssignmentPattern" }>,
  sourceCode: SourceCode,
): boolean {
  const loader = parentOf(pattern);
  if (
    pattern.left.type !== "Identifier" ||
    loader === null ||
    moduleFunctionArity(loader) !== 1 ||
    !isWholeEnvironment(pattern.right, sourceCode)
  )
    return false;
  const variable = stableAliasBinding(pattern.left, sourceCode, new Set());
  const reads =
    variable?.references.filter((ref) => ref.isRead() && !typeOnlyReference(ref)) ?? [];
  return (
    reads.length > 0 &&
    reads.length <= 128 &&
    reads.every((ref) => {
      const input = outerExpression(ref.identifier);
      const call = parentOf(input);
      return (
        call?.type === "CallExpression" &&
        call.arguments[0] === input &&
        !isClosedIdentityAdapter(call, sourceCode) &&
        isValidationCall(call, sourceCode) &&
        enclosingFunction(call) === loader
      );
    })
  );
}

function enclosingFunction(node: Node): Node | null {
  let owner = parentOf(node);
  for (let ancestors = 64; owner !== null && !FUNCTION_TYPES.has(owner.type); ancestors--) {
    if (ancestors <= 0) return null;
    owner = parentOf(owner);
  }
  return owner;
}

/** Count the parameters of a function the module itself declares; callbacks, methods and nested helpers have none. */
function moduleFunctionArity(node: Node): number | null {
  let declaration: Node | null;
  switch (node.type) {
    case "FunctionDeclaration":
      declaration = node;
      break;
    case "FunctionExpression":
    case "ArrowFunctionExpression": {
      const declarator = parentOf(node);
      if (declarator?.type !== "VariableDeclarator" || declarator.init !== node) return null;
      declaration = parentOf(declarator);
      if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return null;
      break;
    }
    default:
      return null;
  }
  if (node.generator || declaration === null) return null;
  const owner = parentOf(declaration);
  return owner?.type === "Program" ||
    (owner?.type === "ExportNamedDeclaration" && parentOf(owner)?.type === "Program")
    ? node.params.length
    : null;
}

/** A returned value reaches validation when every call of its stable private helper does. */
function helperResultValidated(
  node: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable>,
  depth: number,
  flow: ValidationFlow,
): boolean {
  let helper: Node | null = node;
  for (let ancestors = 32; helper !== null && !FUNCTION_TYPES.has(helper.type); ancestors--) {
    if (ancestors <= 0) return false;
    helper = parentOf(helper);
  }
  const variable = helper === null ? null : helperBinding(helper, sourceCode, seen);
  if (variable === null) return false;
  const reads = variable.references.filter((ref) => ref.isRead() && !typeOnlyReference(ref));
  const next = new Set([...seen, variable]);
  if (reads.length > 128) return true;
  return (
    reads.length > 0 &&
    reads.every((ref) => {
      const callee = outerExpression(ref.identifier);
      const call = parentOf(callee);
      return (
        call?.type === "CallExpression" &&
        call.callee === callee &&
        !call.optional &&
        reachesValidation(call, sourceCode, next, depth + 1, flow)
      );
    })
  );
}

/** Resolve a nonexported function declaration or const-held function expression. */
function helperBinding(
  helper: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable>,
): TsVariable | null {
  if (
    (helper.type !== "FunctionDeclaration" &&
      helper.type !== "FunctionExpression" &&
      helper.type !== "ArrowFunctionExpression") ||
    helper.async ||
    helper.generator
  )
    return null;
  if (helper.type === "FunctionDeclaration") {
    const exported = parentOf(helper);
    return helper.id === null ||
      exported?.type === "ExportNamedDeclaration" ||
      exported?.type === "ExportDefaultDeclaration"
      ? null
      : stableAliasBinding(helper.id, sourceCode, seen);
  }
  const declarator = parentOf(helper);
  const declaration = declarator === null ? null : parentOf(declarator);
  return declarator?.type === "VariableDeclarator" &&
    declarator.init === helper &&
    declarator.id.type === "Identifier" &&
    declaration?.type === "VariableDeclaration" &&
    declaration.kind === "const" &&
    parentOf(declaration)?.type !== "ExportNamedDeclaration"
    ? stableAliasBinding(declarator.id, sourceCode, seen)
    : null;
}

/** Prove only an exact runtime identity, without interpreting arbitrary loader bodies. */
function identityFunction(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "ArrowFunctionExpression" &&
    value.type !== "FunctionExpression" &&
    value.type !== "FunctionDeclaration" || value.async ||
    (value.type !== "ArrowFunctionExpression" && value.generator) ||
    value.params.length !== 1) return false;
  const [parameter] = value.params;
  if (parameter?.type !== "Identifier" || value.body === null) return false;
  let returned: Node = value.body;
  if (returned.type === "BlockStatement") {
    const [statement] = returned.body;
    if (
      returned.body.length !== 1 ||
      statement?.type !== "ReturnStatement" ||
      statement.argument === null
    )
      return false;
    returned = statement.argument;
  }
  const result = unwrapExpression(returned);
  return result.type === "Identifier" && result.name === parameter.name;
}

/** No alias, mutation, exported receiver or extra method is admitted by this proof. */
function isClosedIdentityAdapter(node: ESTree.CallExpression, sourceCode: SourceCode): boolean {
  const callee = unwrapExpression(node.callee);
  const member = callee.type === "MemberExpression" ? callee : null;
  const receiver = member === null ? callee : unwrapExpression(member.object);
  const method = member === null ? null : getPropertyName(member);
  const output = parentOf(outerExpression(node));
  if (node.arguments.length !== 1 ||
    node.arguments[0]?.type === "SpreadElement" ||
    node.optional ||
    member?.optional ||
    output?.type === "AwaitExpression" ||
    output?.type === "ChainExpression" || receiver.type !== "Identifier" ||
    (member === null ? receiver.name !== "createEnv" : method !== "parse" && method !== "safeParse")) return false;
  const variable = findVariable(sourceCode.getScope(receiver), receiver.name);
  if (
    variable?.defs.length !== 1 ||
    variable.references.length > 128 ||
    !stableValueBinding(variable)
  )
    return false;
  const value = privateIdentityValue(variable);
  if (value === null) return false;
  const methods = member === null ? null : identityMethods(value);
  if (member !== null && (methods === null || !methods.has(method ?? "")) || member === null && !identityFunction(value)) return false;
  return identityReferences(variable, methods) && closedIdentityModule(sourceCode);
}

/** Resolve only private const/function definitions outside namespace ownership. */
function privateIdentityValue(variable: TsVariable): Node | null {
  const definition = variable.defs[0]?.node;
  if (definition === undefined) return null;
  let value: Node = definition;
  let declaration = parentOf(definition);
  if (definition.type === "VariableDeclarator") {
    if (
      definition.id.type !== "Identifier" ||
      definition.init === null ||
      declaration?.type !== "VariableDeclaration" ||
      declaration.kind !== "const"
    )
      return null;
    value = unwrapExpression(definition.init);
    declaration = parentOf(declaration);
  } else if (definition.type !== "FunctionDeclaration") return null;
  if (
    declaration?.type === "ExportNamedDeclaration" ||
    declaration?.type === "ExportDefaultDeclaration"
  )
    return null;
  let ancestor: Node | null = declaration;
  let ancestors = 32;
  while (ancestor !== null && ancestor.type !== "Program") {
    if (
      ancestors-- <= 0 ||
      ancestor.type === "TSModuleBlock" ||
      ancestor.type === "TSModuleDeclaration"
    )
      return null;
    ancestor = parentOf(ancestor);
  }
  return value;
}

/** Private bindings cannot be rewritten through a public namespace or direct eval. */
function closedIdentityModule(sourceCode: SourceCode): boolean {
  if (
    !sourceCode.ast.body.some(
      (statement) =>
        statement.type === "ImportDeclaration" ||
        statement.type === "ExportNamedDeclaration" ||
        statement.type === "ExportDefaultDeclaration" ||
        statement.type === "ExportAllDeclaration",
    )
  )
    return false;
  let remaining = 512;
  for (const scope of sourceCode.scopeManager.scopes) {
    for (const reference of scope.references) {
      if (remaining-- <= 0 || reference.identifier.name === "eval" && !typeOnlyReference(tsReference(reference))) return false;
    }
  }
  return true;
}

function identityMethods(value: Node): ReadonlySet<string> | null {
  if (
    value.type !== "ObjectExpression" ||
    value.properties.length === 0 ||
    value.properties.length > 2
  )
    return null;
  const methods = new Set<string>();
  for (const property of value.properties) {
    if (
      property.type !== "Property" ||
      property.kind !== "init" ||
      !identityFunction(property.value)
    )
      return null;
    const name = getPropertyName(property);
    if ((name !== "parse" && name !== "safeParse") || methods.has(name)) return null;
    methods.add(name);
  }
  return methods;
}

function identityReferences(variable: TsVariable, methods: ReadonlySet<string> | null): boolean {
  return variable.references.every((reference) => {
    if (reference.init === true || typeOnlyReference(reference)) return true;
    let target = outerExpression(reference.identifier);
    if (methods !== null) {
      const property = parentOf(target);
      if (
        property?.type !== "MemberExpression" ||
        property.object !== target ||
        property.optional ||
        !methods.has(getPropertyName(property) ?? "")
      )
        return false;
      target = outerExpression(property);
    }
    const use = parentOf(target);
    return (
      use?.type === "CallExpression" &&
      use.callee === target &&
      !use.optional &&
      parentOf(use)?.type !== "ChainExpression"
    );
  });
}

/** A declaration elsewhere in a module does not validate this particular read. */
function isValidationCall(node: ESTree.CallExpression, sourceCode: SourceCode): boolean {
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") {
    // Preserve existing project loaders; prove renamed T3 imports independently.
    if (callee.name === "createEnv") return true;
    const binding = findVariable(sourceCode.getScope(callee), callee.name);
    const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
    const declaration = definition?.parent;
    const specifier = definition?.node;
    return (
      definition?.type === "ImportBinding" &&
      declaration?.type === "ImportDeclaration" &&
      declaration.importKind !== "type" &&
      ["@t3-oss/env-core", "@t3-oss/env-nextjs"].includes(declaration.source.value) &&
      specifier?.type === "ImportSpecifier" &&
      specifier.importKind !== "type" &&
      importSpecifierName(specifier) === "createEnv" &&
      binding !== null &&
      stableValueBinding(binding)
    );
  }
  if (callee.type !== "MemberExpression" || isNativeJsonParse(node, sourceCode)) return false;
  const method = getPropertyName(callee);
  if (method === "parse" || method === "safeParse") return true;
  if (method !== "parseAsync" && method !== "safeParseAsync") return false;
  const value = outerExpression(node);
  const parent = parentOf(value);
  return parent?.type === "AwaitExpression" && parent.argument === value;
}

/** JSON decoding alone does not validate the decoded settings contract. */
function isNativeJsonParse(node: ESTree.CallExpression, sourceCode: SourceCode): boolean {
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "parse") return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier" || receiver.name !== "JSON") return false;
  const binding = findVariable(sourceCode.getScope(receiver), receiver.name);
  return binding === null || binding.defs.length === 0;
}

/** Keep raw input away from arbitrary effects before its validation call. */
function isScalarCoercion(node: ESTree.CallExpression, sourceCode: SourceCode): boolean {
  const callee = unwrapExpression(node.callee);
  if (
    callee.type !== "Identifier" ||
    !["Number", "String", "Boolean", "BigInt"].includes(callee.name) ||
    node.arguments.length !== 1
  )
    return false;
  const binding = findVariable(sourceCode.getScope(callee), callee.name);
  return binding === null || binding.defs.length === 0;
}

/** Follow only the native whole environment and stable aliases, not raw field values. */
function isWholeEnvironment(
  node: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable> = new Set(),
): boolean {
  const value = unwrapExpression(node);
  if (value.type === "MemberExpression")
    return isProcessEnv(value, sourceCode) || isImportMetaEnv(value);
  if (value.type !== "Identifier" || seen.size >= 16) return false;
  const variable = stableAliasBinding(value, sourceCode, seen);
  const definition = variable?.defs[0];
  if (variable === null || definition === undefined) return false;
  const declaration = definition.parent;
  const binding = definition.node;
  if (definition.type === "ImportBinding") {
    return (
      declaration?.type === "ImportDeclaration" &&
      declaration.importKind !== "type" &&
      PROCESS_MODULES.includes(declaration.source.value) &&
      binding.type === "ImportSpecifier" &&
      binding.importKind !== "type" &&
      importSpecifierName(binding) === "env"
    );
  }
  if (
    binding.type !== "VariableDeclarator" ||
    binding.init === null ||
    declaration?.type !== "VariableDeclaration" ||
    declaration.kind !== "const"
  )
    return false;
  if (binding.id.type === "Identifier")
    return isWholeEnvironment(binding.init, sourceCode, new Set([...seen, variable]));
  return (
    binding.id.type === "ObjectPattern" &&
    isNativeProcess(binding.init, sourceCode) &&
    binding.id.properties.some(
      (property) =>
        property.type === "Property" &&
        getPropertyName(property) === "env" &&
        property.value.type === "Identifier" &&
        property.value.name === value.name,
    )
  );
}

function stableAliasBinding(
  node: Identifier,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable>,
): TsVariable | null {
  const variable = findVariable(sourceCode.getScope(node), node.name);
  return variable !== null &&
    variable.defs.length === 1 &&
    !seen.has(variable) &&
    stableValueBinding(variable)
    ? variable
    : null;
}

/** Follow a stable raw input, or each plainly selected field, through every ordinary use. */
function validatedAlias(
  node: ESTree.VariableDeclarator,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable>,
  depth: number,
  flow: ValidationFlow,
): boolean {
  const declaration = parentOf(node);
  if (
    declaration?.type !== "VariableDeclaration" ||
    declaration.kind !== "const" ||
    parentOf(declaration)?.type === "ExportNamedDeclaration"
  )
    return false;
  if (node.id.type === "Identifier") {
    const variable = stableAliasBinding(node.id, sourceCode, seen);
    return variable !== null && validatedBinding(variable, sourceCode, seen, depth, flow);
  }
  if (node.id.type !== "ObjectPattern" || node.id.properties.length === 0 || node.init === null)
    return false;
  if (node.id.properties.length > 128) return true;
  return validatedFields(node.id, node.init, sourceCode, seen, depth, flow);
}

/** Selected field values share the same traversal allowance as their declaration. */
function validatedFields(
  pattern: ESTree.ObjectPattern,
  input: Node,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable>,
  depth: number,
  flow: ValidationFlow,
): boolean {
  const wholeEnvironment = isWholeEnvironment(input, sourceCode);
  for (const property of pattern.properties) {
    if (flow.charge() <= 0) return true;
    if (property.type !== "Property" || property.value.type !== "Identifier") return false;
    const name = getPropertyName(property);
    if (name === null) return false;
    const variable = stableAliasBinding(property.value, sourceCode, seen);
    if (variable === null) return false;
    if (wholeEnvironment && (BUILD_TIME_CONSTANTS.has(name) || PLATFORM_MARKERS.has(name)))
      continue;
    if (!validatedBinding(variable, sourceCode, seen, depth, flow)) return false;
  }
  return true;
}

function validatedBinding(
  variable: TsVariable,
  sourceCode: SourceCode,
  seen: ReadonlySet<TsVariable>,
  depth: number,
  flow: ValidationFlow,
): boolean {
  const reads = variable.references.filter((ref) => ref.isRead() && !typeOnlyReference(ref));
  const next = new Set([...seen, variable]);
  if (reads.length > 128) return true;
  return (
    reads.length > 0 &&
    reads.every((ref) => {
      if (reachesValidation(ref.identifier, sourceCode, next, depth + 1, flow)) return true;
      const normalized = normalizedConditional(ref.identifier, reads);
      return (
        normalized !== null && reachesValidation(normalized, sourceCode, next, depth + 1, flow)
      );
    })
  );
}

const PRESENCE_OPERATORS: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);

/** A presence test choosing between this alias and a default keeps the alias as the parsed value. */
function normalizedConditional(
  identifier: Node,
  reads: readonly TsReference[],
): Node | null {
  let test = outerExpression(identifier);
  let parent = parentOf(test);
  if (
    (parent?.type === "BinaryExpression" &&
      PRESENCE_OPERATORS.has(parent.operator) &&
      isAbsentValue(parent.left === test ? parent.right : parent.left)) ||
    (parent?.type === "UnaryExpression" && parent.operator === "!")
  ) {
    test = outerExpression(parent);
    parent = parentOf(test);
  }
  while (parent?.type === "LogicalExpression" && parent.operator !== "??") {
    test = outerExpression(parent);
    parent = parentOf(test);
  }
  if (parent?.type !== "ConditionalExpression" || parent.test !== test) return null;
  const arms = [parent.consequent, parent.alternate];
  return reads.some((ref) => arms.some((arm) => isWithin(ref.identifier, arm))) ? parent : null;
}

/** Absent and empty values: `undefined`, `null` and `""`. */
function isAbsentValue(node: Node): boolean {
  const value = unwrapExpression(node);
  return (
    (value.type === "Identifier" && value.name === "undefined") ||
    (value.type === "Literal" && (value.value === null || value.value === ""))
  );
}

function isWithin(node: Node, ancestor: Node): boolean {
  let current: Node | null = node;
  for (let steps = 32; current !== null && steps > 0; steps--) {
    if (current === ancestor) return true;
    current = parentOf(current);
  }
  return false;
}

/** Preserve host-marker extraction without exempting arbitrary raw field patterns. */
function isPlatformExtraction(node: Node, sourceCode: SourceCode): boolean {
  const declaration = parentOf(node);
  return (
    declaration?.type === "VariableDeclarator" &&
    declaration.init === node &&
    declaration.id.type === "ObjectPattern" &&
    declaration.id.properties.length > 0 &&
    declaration.id.properties.length <= 128 &&
    declaration.id.properties.every((property) => {
      if (property.type !== "Property" || property.value.type !== "Identifier") return false;
      const name = getPropertyName(property);
      return name !== null && (BUILD_TIME_CONSTANTS.has(name) || PLATFORM_MARKERS.has(name));
    }) &&
    isWholeEnvironment(node, sourceCode) &&
    validatedAlias(declaration, sourceCode, new Set(), 0, createValidationFlow())
  );
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow direct `process.env` and `import.meta.env` reads outside validated boundaries.",
      url: docsUrl("no-raw-env"),
    },
    schema: [],
    messages: {
      noRawEnv:
        "Read one shared settings object validated at startup with Zod (or the existing typed settings loader). Parse required environment values once at the boundary and inject or import the validated result.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let reads: Node[] = [];
    let boundaryFile = false;

    function recordRead(node: Node): void {
      if (
        !isExemptVariableAccess(node) &&
        !isWriteTarget(node) &&
        !isPlatformExtraction(node, sourceCode) &&
        !(isWholeEnvSpread(node) && !boundaryFile)
      )
        reads.push(node);
    }

    function recordAlias(node: Identifier): void {
      const variable = findVariable(sourceCode.getScope(node), node.name);
      if (variable?.defs.length !== 1 || !stableValueBinding(variable)) return;
      for (const reference of variable.references) {
        if (reference.isRead() && !typeOnlyReference(reference)) recordRead(reference.identifier);
      }
    }

    return {
      before() {
        const filename = context.filename;
        const file = { filename, cwd: context.cwd };
        boundaryFile = ENV_BOUNDARY_FILE_RE.test(filename);
        if (
          isTestFile(file) ||
          (isScriptFile(file) && !boundaryFile) ||
          CONFIG_FILE_RE.test(filename)
        ) {
          return false;
        }
        sourceCode = context.sourceCode;
        reads = [];
        return undefined;
      },
      ImportDeclaration(node: ESTree.ImportDeclaration): void {
        if (node.importKind === "type" || !PROCESS_MODULES.includes(node.source.value)) return;
        for (const specifier of node.specifiers) {
          if (
            specifier.type === "ImportSpecifier" &&
            specifier.importKind !== "type" &&
            importSpecifierName(specifier) === "env"
          )
            recordAlias(specifier.local);
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const declaration = parentOf(node);
        if (
          node.id.type !== "ObjectPattern" ||
          node.init === null ||
          declaration?.type !== "VariableDeclaration" ||
          declaration.kind !== "const" ||
          !isNativeProcess(node.init, sourceCode)
        )
          return;
        for (const property of node.id.properties) {
          if (
            property.type === "Property" &&
            getPropertyName(property) === "env" &&
            property.value.type === "Identifier"
          )
            recordAlias(property.value);
        }
      },
      MemberExpression(node: ESTree.MemberExpression): void {
        if (isProcessEnv(node, sourceCode) || isImportMetaEnv(node)) recordRead(node);
      },
      "Program:exit"(): void {
        for (const node of reads) {
          const flow = createValidationFlow(!boundaryFile);
          if (!reachesValidation(node, sourceCode, new Set(), 0, flow))
            context.report({ node, messageId: "noRawEnv" });
        }
      },
    };
  },
});
