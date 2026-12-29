/**
 * @fileoverview prefer-readonly-component-props — Require readonly properties on exported React component prop contracts.
 */

import { createHash } from "node:crypto";
import type { Fixer, Suggestion } from "@oxlint/plugins";
import type { Node as TsNode, SourceFile, TypeNode } from "tsrs/ast";
import type { Symbol as TsSymbol, Type } from "tsrs/sync";

import { type Context, defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, isWrittenOrDeleted, outerExpression, parentOf, unwrapExpression, type VisitorKeys } from "../utils/ast.js";
import { declarationNode, nativeTypes, type NativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import {
  enclosingFunction,
  isConstDeclaration,
  stableConstInitializer,
  stableValueBinding,
  typeOnlyReference,
} from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { typeBinding } from "../utils/type-binding.js";
import { isImportedCall } from "./_import-binding.js";

const BASE_UI_RENDER = "@base-ui/react/use-render";
const RENDER_MODULES: ReadonlySet<string> = new Set([BASE_UI_RENDER]);
const RENDER_HOOKS: ReadonlySet<string> = new Set(["useRender"]);
const NAME = "prefer-readonly-component-props";
const DESCRIPTION = "Require readonly properties on exported React component prop contracts.";
const PROPS_NAME_PATTERN = /^(?:[A-Z][A-Za-z0-9]*)?Props$/u;
const PASCAL_CASE_PATTERN = /^[A-Z][A-Za-z0-9]*$/u;
const NON_TS_JS_EXT = /\.[cm]?jsx?$/i;
const NON_JSX_TS_EXT = /\.[cm]?ts$/i;
const NO_DEFAULT_LIB = /^\/\s*<reference\b[^>]*\bno-default-lib\s*=\s*["']true["']/u;
const JSX_DIRECTIVE = /@jsx(?:ImportSource|Runtime|Frag)?(?:\s|$)/iu;
// @types/react 19.3.3 index.d.ts. Its managed attributes preserve plain function props.
const REACT_DECLARATION_SHA256 = "1b275182d00cb42b6420064dc5c2f586939d05e3abbe3aad0d3e5f370e1a78aa";
const verifiedReactDeclarations = new WeakMap<SourceFile, boolean>();
const DOM_GLOBALS: ReadonlySet<string> = new Set(["document", "window"]);
const FC_TYPE_NAMES: ReadonlySet<string> = new Set([
  "FC",
  "FunctionComponent",
  "VFC",
  "VoidFunctionComponent",
  "SFC",
  "StatelessComponent",
]);
const MUTABLE_CONTAINER_TYPES: ReadonlySet<string> = new Set(["Array", "Record"]);

interface FileWriteContext {
  readonly propsParams: ReadonlySet<TsVariable>;
  readonly propsRestCopies: ReadonlySet<TsVariable>;
  readonly safeDirectProps: ReadonlyMap<TsVariable, ReadonlySet<string>>;
  readonly safeNamedDecls: ReadonlyMap<string, ReadonlySet<PropsDeclaration>>;
}

type PropsDeclaration = ESTree.TSInterfaceDeclaration | ESTree.TSTypeAliasDeclaration;
type ComponentFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

interface TopLevelPropsDecl {
  readonly decl: PropsDeclaration;
  readonly exported: boolean;
}

interface UnwrappedComponent {
  readonly fn: ComponentFunction;
  readonly forwardRefPropsType: ESTree.TSType | undefined;
}

interface RecordedComponent {
  readonly fn: ComponentFunction;
  readonly paramType: ESTree.TSType | undefined;
  readonly extraPropType: ESTree.TSType | undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    hasSuggestions: true,
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [{
      type: "object",
      properties: { fixStyle: { enum: ["property", "private-wrapper"] } },
      additionalProperties: false,
    }],
    messages: {
      mutableComponentProp:
        "Mark React component prop `{{name}}` as `readonly` (or wrap the props type in `Readonly<...>`) so props remain immutable.",
      wrapProps: "Wrap the whole props literal in `Readonly<...>`.",
    },
  },
  createOnce(context) {
    const declarations = new Map<string, TopLevelPropsDecl[]>();
    const exportedPropsNames = new Set<string>();
    const componentParamTypes = new Set<string>();
    const components: RecordedComponent[] = [];
    const reported = new Set<ESTree.TSPropertySignature>();
    let allowJsx = false;
    let writtenNames: ReadonlySet<string> | null = null;
    let cachedFileWrittenByKey: boolean | undefined;

    function inspectStatement(statement: ESTree.Statement): void {
      if (statement.type === "ExportNamedDeclaration") {
        inspectExportNamed(statement);
        return;
      }
      if (statement.type === "ExportDefaultDeclaration") {
        inspectExportDefault(statement);
        return;
      }
      if (
        statement.type === "TSInterfaceDeclaration" ||
        statement.type === "TSTypeAliasDeclaration" ||
        statement.type === "FunctionDeclaration" ||
        statement.type === "VariableDeclaration"
      ) {
        inspectDeclaration(statement, false);
      }
    }

    function inspectExportNamed(statement: ESTree.ExportNamedDeclaration): void {
      const { declaration } = statement;
      if (declaration !== null) {
        inspectDeclaration(declaration, true);
        return;
      }
      if (statement.source !== null) return;
      for (const specifier of statement.specifiers) {
        if (specifier.local.type !== "Identifier") continue;
        const exportedAsProps =
          PROPS_NAME_PATTERN.test(specifier.local.name) ||
          (specifier.exported.type === "Identifier" && PROPS_NAME_PATTERN.test(specifier.exported.name));
        if (exportedAsProps) exportedPropsNames.add(specifier.local.name);
      }
    }

    function inspectExportDefault(statement: ESTree.ExportDefaultDeclaration): void {
      const { declaration } = statement;
      if (declaration.type === "TSInterfaceDeclaration") {
        recordDeclaration(declaration, true);
        return;
      }
      if (!allowJsx) return;
      if (declaration.type === "FunctionDeclaration") {
        inspectFunctionDeclaration(declaration, true);
        return;
      }
      if (
        declaration.type === "ArrowFunctionExpression" ||
        declaration.type === "FunctionExpression" ||
        declaration.type === "CallExpression" ||
        declaration.type === "TSAsExpression" ||
        declaration.type === "TSSatisfiesExpression" ||
        declaration.type === "TSNonNullExpression"
      ) {
        const unwrapped = unwrapComponentInit(declaration);
        if (unwrapped !== null) {
          inspectComponent(unwrapped.fn, unwrapped.forwardRefPropsType);
        }
      }
    }

    function inspectDeclaration(declaration: ESTree.Declaration, exported: boolean): void {
      if (declaration.type === "TSInterfaceDeclaration" || declaration.type === "TSTypeAliasDeclaration") {
        recordDeclaration(declaration, exported);
        return;
      }
      if (!allowJsx) return;
      if (declaration.type === "FunctionDeclaration") {
        inspectFunctionDeclaration(declaration, false);
        return;
      }
      if (declaration.type === "VariableDeclaration") {
        inspectVariableDeclaration(declaration);
      }
    }

    function recordDeclaration(decl: PropsDeclaration, exported: boolean): void {
      if (decl.declare) return;
      const name = decl.id.name;
      const existing = declarations.get(name);
      if (existing === undefined) {
        declarations.set(name, [{ decl, exported }]);
        return;
      }
      existing.push({ decl, exported });
    }

    function inspectFunctionDeclaration(node: ESTree.Function, isDefaultExport: boolean): void {
      const isComponentName = node.id === null ? isDefaultExport : PASCAL_CASE_PATTERN.test(node.id.name);
      if (!isComponentName) return;
      inspectComponent(node, undefined);
    }

    function inspectVariableDeclaration(declaration: ESTree.VariableDeclaration): void {
      for (const declarator of declaration.declarations) {
        if (declarator.id.type !== "Identifier" || !PASCAL_CASE_PATTERN.test(declarator.id.name)) continue;
        const unwrapped = unwrapComponentInit(declarator.init);
        if (unwrapped === null) continue;
        const extraPropType = unwrapped.forwardRefPropsType ?? fcPropsType(declarator.id);
        inspectComponent(unwrapped.fn, extraPropType);
      }
    }

    function inspectComponent(fn: ComponentFunction, extraPropType: ESTree.TSType | undefined): void {
      const paramType = firstParamType(fn.params);
      if (fn.body == null || (!hasInspectableType(paramType) && !hasInspectableType(extraPropType))) return;
      const source = context.sourceCode;
      if (!containsJsx(fn.body, source.visitorKeys) && !returnsBaseUiElement(source, fn.body)) return;
      if (paramType !== undefined) collectTypeRefs(paramType);
      if (extraPropType !== undefined) collectTypeRefs(extraPropType);
      components.push({ fn, paramType, extraPropType });
    }

    function collectTypeRefs(typeNode: ESTree.TSType): void {
      if (isReadonlyWrapped(typeNode)) return;
      if (typeNode.type === "TSParenthesizedType") {
        collectTypeRefs(typeNode.typeAnnotation);
        return;
      }
      if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
        for (const branch of typeNode.types) collectTypeRefs(branch);
        return;
      }
      if (typeNode.type !== "TSTypeReference") return;
      if (isPropsWithChildren(typeNode.typeName)) {
        const wrapped = typeNode.typeArguments?.params[0];
        if (wrapped !== undefined) collectTypeRefs(wrapped);
        return;
      }
      if (typeNode.typeName.type === "Identifier") {
        const { name } = typeNode.typeName;
        if (enclosingFunction(typeNode)?.typeParameters?.params.some((parameter) => parameter.name.name === name)) return;
        componentParamTypes.add(name);
      }
    }

    function inspectRecordedComponents(): void {
      for (const { paramType, extraPropType } of components) {
        if (paramType !== undefined) inspectTypeNode(paramType);
        if (extraPropType !== undefined) inspectTypeNode(extraPropType);
      }
    }

    function isPropsContract(name: string, exported: boolean): boolean {
      return (exported && PROPS_NAME_PATTERN.test(name)) || exportedPropsNames.has(name) || componentParamTypes.has(name);
    }

    function inspectRecordedDeclarations(): void {
      for (const [name, entries] of declarations) {
        for (const { decl, exported } of entries) {
          if (!isPropsContract(name, exported)) continue;
          if (decl.type === "TSInterfaceDeclaration") {
            reportMutableMembers(decl.body.body, undefined);
          } else {
            inspectTypeNode(decl.typeAnnotation);
          }
        }
      }
    }

    function inspectTypeNode(typeNode: ESTree.TSType): void {
      if (isReadonlyWrapped(typeNode)) return;
      if (typeNode.type === "TSTypeLiteral") {
        reportMutableMembers(typeNode.members, typeNode);
        return;
      }
      if (typeNode.type === "TSParenthesizedType") {
        inspectTypeNode(typeNode.typeAnnotation);
        return;
      }
      if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
        for (const branch of typeNode.types) inspectTypeNode(branch);
        return;
      }
      if (typeNode.type === "TSTypeReference" && isPropsWithChildren(typeNode.typeName)) {
        const wrapped = typeNode.typeArguments?.params[0];
        if (wrapped !== undefined) inspectTypeNode(wrapped);
      }
    }

    function reportMutableMembers(
      members: readonly ESTree.TSSignature[],
      literal: ESTree.TSTypeLiteral | undefined,
    ): void {
      const source = context.sourceCode;
      const fixOptions = context.options[0] as { readonly fixStyle?: string } | undefined;
      const preferWrapper = fixOptions?.fixStyle === "private-wrapper";
      let wrapper: Suggestion | null | undefined;
      for (const member of members) {
        if (member.type !== "TSPropertySignature" || member.readonly || member.computed || reported.has(member)) {
          continue;
        }
        reported.add(member);
        const name = member.key.type === "Identifier" ? member.key.name : source.getText(member.key);
        const writtenName = member.key.type === "Literal" ? String(member.key.value) : name;
        writtenNames ??= writtenMemberNames(source);
        const keepMutable = fileWrittenByKey();
        const firstFinding = wrapper === undefined;
        if (firstFinding) wrapper = keepMutable || literal === undefined ? null : readonlyWrapperSuggestion(literal, context) ?? null;
        const fixable = !(preferWrapper && wrapper) && !writtenNames.has(writtenName) && !keepMutable;
        context.report({
          node: member,
          messageId: "mutableComponentProp",
          data: { name },
          ...(fixable && ({ fix: (fixer: Fixer) => fixer.insertTextBefore(member.key, "readonly ") })),
          ...(!!(firstFinding && wrapper) && ({ suggest: [wrapper] })),
        });
      }
    }

    function fileWrittenByKey(): boolean {
      cachedFileWrittenByKey ??= writesPropsByKey(context.sourceCode, context.sourceCode.ast, buildFileWriteContext());
      return cachedFileWrittenByKey;
    }

    function buildFileWriteContext(): FileWriteContext {
      const source = context.sourceCode;
      const contracts = new Set(
        [...declarations].flatMap(([name, entries]) =>
          entries.some(({ exported }) => isPropsContract(name, exported)) ? [name] : [],
        ),
      );
      const propsParams = new Set<TsVariable>();
      const propsRestCopies = new Set<TsVariable>();
      const safeDirectProps = new Map<TsVariable, ReadonlySet<string>>();
      for (const { fn, paramType, extraPropType } of components) {
        collectComponentWriteContext(source, fn, paramType, extraPropType, propsParams, propsRestCopies, safeDirectProps);
      }
      return {
        propsParams,
        propsRestCopies,
        safeDirectProps,
        safeNamedDecls: unrelatedTopLevelDecls(contracts, declarations),
      };
    }

    return {
      before() {
        declarations.clear();
        exportedPropsNames.clear();
        componentParamTypes.clear();
        components.length = 0;
        reported.clear();
        writtenNames = null;
        cachedFileWrittenByKey = undefined;
        const text = context.sourceCode.text;
        if (isTestFile(context) || isGeneratedFile(context, text) || NON_TS_JS_EXT.test(context.filename)) {
          return false;
        }
        allowJsx = !NON_JSX_TS_EXT.test(context.filename);
        if (!allowJsx) return text.includes("Props") && text.includes("export");
        return text.includes("<") || text.includes("Props") || text.includes(BASE_UI_RENDER);
      },
      Program(program) {
        for (const statement of program.body) inspectStatement(statement);
        inspectRecordedComponents();
        inspectRecordedDeclarations();
      },
    };
  },
});

/** Every property name this file assigns, updates or deletes on some object: a `readonly` there may no longer compile. */
function writtenMemberNames(source: SourceCode): ReadonlySet<string> {
  const names = new Set<string>();
  const visit = (node: Node): void => {
    if (node.type === "MemberExpression" && isWrittenOrDeleted(node) && !isDomValue(node.object, source)) names.add(staticPropertyName(node, source) ?? source.getText(node.property));
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(source.ast);
  return names;
}

/** Detect dynamic key writes unless the write target is provably unrelated to the props contract. */
function writesPropsByKey(source: SourceCode, root: Node, writeContext: FileWriteContext): boolean {
  const visit = (node: Node): boolean => {
    if (
      node.type === "MemberExpression" &&
      node.computed &&
      isWrittenOrDeleted(node) &&
      !isExactStaticKey(node, source) &&
      !isSafeComputedWriteTarget(node.object, source, writeContext)
    ) {
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  return visit(root);
}

/** True only when the computed key has an exact unwidened literal that `writtenMemberNames` resolves. */
function isExactStaticKey(node: ESTree.MemberExpression, source: SourceCode): boolean {
  const key = node.property;
  if (isPlainStringOrNumberLiteral(key)) return true;
  if (key.type !== "Identifier") return false;
  const local = stableConstInitializer(source, key);
  return local !== null && local.declaration.id.typeAnnotation == null && isPlainStringLiteral(local.value);
}

function isPlainStringLiteral(node: Node): boolean {
  if (node.type === "Literal") return typeof node.value === "string";
  return node.type === "TemplateLiteral" && node.expressions.length === 0;
}

function isPlainStringOrNumberLiteral(node: Node): boolean {
  return (node.type === "Literal" && typeof node.value === "number") || isPlainStringLiteral(node);
}

function collectComponentWriteContext(
  source: SourceCode,
  fn: ComponentFunction,
  paramType: ESTree.TSType | undefined,
  extraPropType: ESTree.TSType | undefined,
  propsParams: Set<TsVariable>,
  propsRestCopies: Set<TsVariable>,
  safeDirectProps: Map<TsVariable, ReadonlySet<string>>,
): void {
  const first = fn.params[0];
  const hasThisParam = first?.type === "Identifier" && first.name === "this";
  const param = hasThisParam ? fn.params[1] : first;
  if (param === undefined) return;
  const binding = param.type === "AssignmentPattern" ? param.left : param;
  const inlineLiteral =
    !hasThisParam && fn.typeParameters == null && extraPropType === undefined && paramType?.type === "TSTypeLiteral"
      ? paramType
      : undefined;
  switch (binding.type) {
    case "Identifier":
      recordIdentifierPropsParam(source, fn, binding, inlineLiteral, propsParams, safeDirectProps);
      return;
    case "ObjectPattern":
      if (inlineLiteral !== undefined) recordRestPropsCopy(source, fn, binding, propsRestCopies);
      return;
    case "ArrayPattern":
    case "AssignmentPattern":
    case "RestElement":
    case "TSParameterProperty":
      return;
  }
}

function recordIdentifierPropsParam(
  source: SourceCode,
  fn: ComponentFunction,
  binding: ESTree.BindingIdentifier,
  inlineLiteral: ESTree.TSTypeLiteral | undefined,
  propsParams: Set<TsVariable>,
  safeDirectProps: Map<TsVariable, ReadonlySet<string>>,
): void {
  const propsParam = findDeclaredVariable(source, fn, binding);
  if (propsParam === undefined) return;
  propsParams.add(propsParam);
  const safeProps = inlineLiteral === undefined ? undefined : mutableContainerPropNames(inlineLiteral, source);
  if (safeProps !== undefined) safeDirectProps.set(propsParam, safeProps);
}

function recordRestPropsCopy(
  source: SourceCode,
  fn: ComponentFunction,
  binding: ESTree.ObjectPattern,
  propsRestCopies: Set<TsVariable>,
): void {
  const rest = binding.properties.find((property) => property.type === "RestElement");
  if (rest?.type !== "RestElement" || rest.argument.type !== "Identifier") return;
  const propsRestCopy = findDeclaredVariable(source, fn, rest.argument);
  if (propsRestCopy !== undefined) propsRestCopies.add(propsRestCopy);
}

function mutableContainerPropNames(literal: ESTree.TSTypeLiteral, source: SourceCode): ReadonlySet<string> | undefined {
  const names = new Set<string>();
  for (const member of literal.members) {
    if (
      member.type === "TSPropertySignature" &&
      !member.computed &&
      member.key.type === "Identifier" &&
      member.typeAnnotation != null &&
      isMutableContainerType(member.typeAnnotation.typeAnnotation, source)
    ) {
      names.add(member.key.name);
    }
  }
  return names.size > 0 ? names : undefined;
}

function findDeclaredVariable(source: SourceCode, owner: Node, id: ESTree.BindingIdentifier): TsVariable | undefined {
  return (source.getDeclaredVariables(owner) as TsVariable[]).find((variable) =>
    variable.identifiers.some((identifier) => identifier === id),
  );
}

/** Non-generic, unextended top-level interfaces and plain literal type aliases outside the props contracts. */
function unrelatedTopLevelDecls(
  contracts: ReadonlySet<string>,
  declarations: ReadonlyMap<string, readonly TopLevelPropsDecl[]>,
): ReadonlyMap<string, ReadonlySet<PropsDeclaration>> {
  const safe = new Map<string, ReadonlySet<PropsDeclaration>>();
  for (const [name, entries] of declarations) {
    if (contracts.has(name)) continue;
    if (entries.every(({ decl }) => isPlainUnextendedDecl(decl))) {
      safe.set(name, new Set(entries.map(({ decl }) => decl)));
    }
  }
  return safe;
}

function isPlainUnextendedDecl(decl: PropsDeclaration): boolean {
  if (decl.typeParameters != null) return false;
  if (decl.type === "TSInterfaceDeclaration") return decl.extends.length === 0;
  return decl.typeAnnotation.type === "TSTypeLiteral";
}

/** Prove that a dynamic write target cannot inherit `readonly` from the props contract. */
function isSafeComputedWriteTarget(node: Node, source: SourceCode, writeContext: FileWriteContext): boolean {
  if (
    node.type === "MemberExpression" &&
    !node.computed &&
    node.object.type === "Identifier" &&
    node.property.type === "Identifier"
  ) {
    const owner = findVariable(source.getScope(node.object), node.object.name);
    const safeProps = owner === null ? undefined : writeContext.safeDirectProps.get(owner);
    return (
      owner !== null &&
      safeProps?.has(node.property.name) === true &&
      directPropNeverNarrowed(owner, node.property.name)
    );
  }
  if (node.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(node), node.name);
  if (variable === null || writeContext.propsParams.has(variable) || !variableNeverNarrowed(variable)) return false;
  if (writeContext.propsRestCopies.has(variable) && stableValueBinding(variable)) return true;
  return (
    hasSafeTypeAnnotation(variable, source, writeContext.safeNamedDecls) ||
    isFreshMutableLiteralConst(variable, source)
  );
}

/** True when no read of `variable` can act as a type guard, assertion function, `instanceof`, `in`, or equality check. */
function variableNeverNarrowed(variable: TsVariable): boolean {
  return variable.references.every((reference) => {
    if (!reference.isRead() || typeOnlyReference(reference)) return true;
    return isNonNarrowingUse(outerExpression(reference.identifier));
  });
}

function directPropNeverNarrowed(propsParam: TsVariable, propName: string): boolean {
  return (
    stableValueBinding(propsParam) &&
    propsParam.references.every((reference) => {
      if (!reference.isRead() || typeOnlyReference(reference)) return true;
      const expr = outerExpression(reference.identifier);
      if (!isNonNarrowingUse(expr)) return false;
      const parent = parentOf(expr);
      if (
        parent?.type === "MemberExpression" &&
        parent.object === expr &&
        (parent.computed || (parent.property.type === "Identifier" && parent.property.name === propName))
      ) {
        return isNonNarrowingUse(outerExpression(parent));
      }
      return true;
    })
  );
}

function isNonNarrowingUse(expr: Node): boolean {
  const parent = parentOf(expr);
  if (parent === null) return false;
  if (parent.type === "MemberExpression") {
    if (parent.object !== expr) return false;
    const member = outerExpression(parent);
    const memberChain = parentOf(member);
    const container = memberChain?.type === "ChainExpression" ? outerExpression(memberChain) : member;
    const memberParent = parentOf(container);
    return !(
      (memberParent?.type === "CallExpression" && memberParent.callee === container) ||
      (memberParent?.type === "TaggedTemplateExpression" && memberParent.tag === container)
    );
  }
  return (
    (parent.type === "VariableDeclarator" && parent.init === expr) ||
    (parent.type === "AssignmentExpression" && parent.right === expr) ||
    (parent.type === "ReturnStatement" && parent.argument === expr) ||
    (parent.type === "JSXExpressionContainer" && parent.expression === expr) ||
    (parent.type === "Property" && parent.value === expr)
  );
}

function hasSafeTypeAnnotation(
  variable: TsVariable,
  source: SourceCode,
  safeNamedDecls: ReadonlyMap<string, ReadonlySet<PropsDeclaration>>,
): boolean {
  return variable.identifiers.some((identifier) => {
    if (identifier.type !== "Identifier" || identifier.typeAnnotation == null) return false;
    const typeNode = identifier.typeAnnotation.typeAnnotation;
    return isMutableContainerType(typeNode, source) || isUnrelatedNamedType(typeNode, source, safeNamedDecls);
  });
}

function isMutableContainerType(typeNode: ESTree.TSType, source: SourceCode): boolean {
  let current = typeNode;
  while (current.type === "TSParenthesizedType") current = current.typeAnnotation;
  if (current.type === "TSArrayType") return true;
  if (current.type === "TSTypeLiteral") {
    return (
      current.members.length > 0 &&
      current.members.every((member) => member.type === "TSIndexSignature" && !member.readonly)
    );
  }
  return (
    current.type === "TSTypeReference" &&
    current.typeName.type === "Identifier" &&
    MUTABLE_CONTAINER_TYPES.has(current.typeName.name) &&
    typeBinding(source, current.typeName) === null
  );
}

function isUnrelatedNamedType(
  typeNode: ESTree.TSType,
  source: SourceCode,
  safeNamedDecls: ReadonlyMap<string, ReadonlySet<PropsDeclaration>>,
): boolean {
  let current = typeNode;
  while (current.type === "TSParenthesizedType") current = current.typeAnnotation;
  if (
    current.type !== "TSTypeReference" ||
    current.typeName.type !== "Identifier" ||
    current.typeArguments != null
  ) {
    return false;
  }
  const expected = safeNamedDecls.get(current.typeName.name);
  if (expected === undefined) return false;
  const resolved = typeBinding(source, current.typeName);
  return (
    resolved !== null &&
    resolved.defs.length > 0 &&
    resolved.defs.every((def) => expected.has(def.node as PropsDeclaration))
  );
}

function isFreshMutableLiteralConst(variable: TsVariable, source: SourceCode): boolean {
  const [def, extra] = variable.defs;
  if (
    def === undefined ||
    extra !== undefined ||
    !stableValueBinding(variable) ||
    def.node.type !== "VariableDeclarator" ||
    def.node.id !== def.name ||
    def.name.typeAnnotation != null ||
    !isConstDeclaration(parentOf(def.node)) ||
    def.node.init === null
  ) {
    return false;
  }
  const init = def.node.init;
  if (init.type === "ArrayExpression") return true;
  if (init.type === "ObjectExpression") {
    return init.properties.every((property) => property.type !== "SpreadElement");
  }
  return init.type === "TSAsExpression" && isMutableContainerType(init.typeAnnotation, source);
}

/** `document.title`, or a const made with `document.createElement(…)` or `new URL(…)`: a platform type, not a props contract. */
function isDomValue(object: Node, source: SourceCode): boolean {
  let value = unwrapExpression(object);
  while (value.type === "MemberExpression") value = unwrapExpression(value.object);
  if (value.type !== "Identifier") return false;
  if (DOM_GLOBALS.has(value.name)) return (findVariable(source.getScope(value), value.name)?.defs.length ?? 0) === 0;
  const declared = stableConstInitializer(source, value)?.declaration;
  if (declared === undefined || declared.id.typeAnnotation != null) return false;
  if (declared.init?.type === "NewExpression") {
    const { callee } = declared.init;
    return callee.type === "Identifier" && (findVariable(source.getScope(callee), callee.name)?.defs.length ?? 0) === 0;
  }
  return declared.init?.type === "CallExpression" && source.getText(declared.init.callee).startsWith("document.createElement");
}

function readonlyWrapperSuggestion(literal: ESTree.TSTypeLiteral, context: Context): Suggestion | undefined {
  const source = context.sourceCode;
  if (!canWrapLiteral(literal, source)) return undefined;
  const tags = privateJsxTags(literal, source);
  if (tags === undefined) return undefined;
  const builtin = tsrsServices(context)?.run((file) => {
    const native = nativeTypes(file);
    const location = native.node(literal);
    return location !== undefined && native.ast.isExternalModule(native.source) &&
      file.program.getCompilerOptions()["noLib"] !== true &&
      jsxPreservesProps(native, tags) &&
      resolvesStandardReadonly(native, location);
  });
  if (builtin !== true) return undefined;
  return { messageId: "wrapProps", fix: (fixer) => fixer.replaceText(literal, `Readonly<${source.getText(literal)}>`) };
}

function canWrapLiteral(literal: ESTree.TSTypeLiteral, source: SourceCode): boolean {
  const { start, end } = literal.loc;
  return end.line > start.line &&
    literal.members.every((member) => {
      // Readonly<infer T> can recover existing modifiers from the wrapped input.
      if (member.type !== "TSPropertySignature" || member.readonly || member.computed ||
        member.loc.start.line <= start.line || member.loc.end.line >= end.line) return false;
      let type = member.typeAnnotation?.typeAnnotation;
      while (type?.type === "TSParenthesizedType") type = type.typeAnnotation;
      return type?.type !== "TSTypeOperator" || type.operator !== "unique";
    }) &&
    source.getCommentsInside(literal).length === 0 &&
    source.getDisableDirectives().directives.length === 0 &&
    !source.getAllComments().some((comment) =>
      JSX_DIRECTIVE.test(comment.value) || (comment.type === "Line" && NO_DEFAULT_LIB.test(comment.value)));
}

function privateJsxTags(literal: ESTree.TSTypeLiteral, source: SourceCode): ESTree.JSXOpeningElement[] | undefined {
  const annotation = parentOf(literal);
  if (annotation?.type !== "TSTypeAnnotation") return undefined;
  // Direct destructuring keeps the complete props type out of the component body.
  const pattern = parentOf(annotation);
  if (pattern?.type !== "ObjectPattern" || pattern.properties.some((property) => property.type === "RestElement")) {
    return undefined;
  }
  // A whole-parameter initializer can make TypeScript infer the complete props type.
  const declaration = parentOf(pattern);
  if (
    declaration?.type !== "FunctionDeclaration" || declaration.id === null || declaration.typeParameters != null ||
    parentOf(declaration)?.type !== "Program"
  ) {
    return undefined;
  }
  const name = declaration.id.name;
  const binding = source.getDeclaredVariables(declaration).find((variable) => variable.name === name);
  if (binding?.defs.length !== 1) return undefined;
  const tags: ESTree.JSXOpeningElement[] = [];
  for (const { identifier } of binding.references) {
    const tag = parentOf(identifier);
    if (
      (tag?.type !== "JSXOpeningElement" && tag?.type !== "JSXClosingElement") ||
      tag.name.type !== "JSXIdentifier" ||
      tag.name.range[0] !== identifier.range[0]
    ) return undefined;
    if (tag.type === "JSXClosingElement") continue;
    if (exposesContextualProps(tag)) return undefined;
    tags.push(tag);
  }
  return tags.length > 0 ? tags : undefined;
}

function exposesContextualProps(tag: ESTree.JSXOpeningElement): boolean {
  if (tag.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute")) return true;
  // A yield under a JSX attribute can expose its contextual type in a generator signature.
  for (let caller = parentOf(tag); caller !== null; caller = parentOf(caller)) {
    if ((caller.type === "FunctionDeclaration" || caller.type === "FunctionExpression") && caller.generator) return true;
  }
  return false;
}

function jsxPreservesProps(native: NativeTypes, tags: readonly ESTree.JSXOpeningElement[]): boolean {
  const { ast, checker, program, sync } = native;
  const { jsx, jsxFactory, jsxImportSource, reactNamespace } = program.getCompilerOptions();
  // Classic and preserved JSX select React.JSX or the global JSX namespace.
  if (
    jsxFactory || jsxImportSource || reactNamespace || jsx === sync.JsxEmit.ReactJSX || jsx === sync.JsxEmit.ReactJSXDev
  ) return false;
  const globalJsx = checker.resolveName("JSX", sync.SymbolFlags.Namespace);
  return tags.every((tag) => {
    const location = native.node(tag);
    if (location === undefined || (!ast.isJsxOpeningElement(location) && !ast.isJsxSelfClosingElement(location))) return false;
    const component = checker.getTypeAtLocation(location.tagName);
    if ((component.flags & (sync.TypeFlags.Any | sync.TypeFlags.Unknown | sync.TypeFlags.Never)) !== 0) return false;
    // The compiler's JSX lookup skips value-only bindings with this name.
    const react = checker.resolveName("React", sync.SymbolFlags.Namespace, location);
    const reactJsx = react === undefined ? undefined : namespaceExport(native, react, "JSX");
    return [reactJsx, globalJsx].every((namespace) => namespace === undefined || (
      intrinsicAttributesPreserveProps(native, namespace) && managedAttributesPreserveProps(native, namespace, component)
    ));
  });
}

function intrinsicAttributesPreserveProps(native: NativeTypes, namespace: TsSymbol): boolean {
  const intrinsic = namespaceExport(native, namespace, "IntrinsicAttributes");
  if (intrinsic === undefined) return true;
  const declaration = singleDeclaration(native, intrinsic);
  if (declaration === undefined || !isVerifiedReactSource(declaration.getSourceFile())) return false;

  // A custom intrinsic member can expose the intersection with the props through polymorphic `this`.
  // Check the inherited declaration as well so an augmentation of React.Attributes falls back.
  const bases = native.checker.getDeclaredTypeOfSymbol(intrinsic).getBaseTypes() ?? [];
  const base = bases[0]?.getSymbol();
  if (bases.length !== 1 || base?.name !== "Attributes") return false;
  const attributes = singleDeclaration(native, base);
  return attributes !== undefined && isVerifiedReactSource(attributes.getSourceFile());
}

function managedAttributesPreserveProps(native: NativeTypes, namespace: TsSymbol, component: Type): boolean {
  const manager = namespaceExport(native, namespace, "LibraryManagedAttributes");
  if (manager === undefined) return true;
  const { ast, checker } = native;
  const declaration = singleDeclaration(native, manager);
  if (
    declaration === undefined || !ast.isTypeAliasDeclaration(declaration) || declaration.typeParameters?.length !== 2 ||
    declaration.typeParameters.some((parameter) => parameter.constraint !== undefined || parameter.defaultType !== undefined)
  ) return false;
  const input = declaration.typeParameters[1];
  if (input !== undefined && isParameterReference(native, declaration.type, input.name.text)) return true;

  // These members select React's memo, lazy and default-props branches.
  return isVerifiedReactSource(declaration.getSourceFile()) &&
    ["type", "_result", "defaultProps"].every((name) => checker.getPropertyOfType(component, name) === undefined);
}

function isVerifiedReactSource(source: SourceFile): boolean {
  const cached = verifiedReactDeclarations.get(source);
  if (cached !== undefined) return cached;
  const verified = createHash("sha256").update(source.text, "utf8").digest("hex") === REACT_DECLARATION_SHA256;
  verifiedReactDeclarations.set(source, verified);
  return verified;
}

function resolvesStandardReadonly(native: NativeTypes, location: TsNode): boolean {
  const symbol = native.checker.resolveName("Readonly", native.sync.SymbolFlags.Type, location, false);
  if (symbol === undefined || !native.file.isDefaultLibrarySymbol(symbol)) return false;
  const declaration = singleDeclaration(native, symbol);
  return declaration !== undefined && native.ast.isTypeAliasDeclaration(declaration) &&
    declaration.getText(declaration.getSourceFile()).replace(/\s+/gu, "") ===
      "typeReadonly<T>={readonly[PinkeyofT]:T[P];};";
}

function isParameterReference(native: NativeTypes, node: TypeNode, name: string): boolean {
  return native.ast.isTypeReferenceNode(node) && native.ast.isIdentifier(node.typeName) && node.typeName.text === name &&
    !node.typeArguments?.length;
}

function namespaceExport(native: NativeTypes, symbol: TsSymbol, name: string): TsSymbol | undefined {
  return native.checker.getExportsOfModule(resolvedAlias(native, symbol)).find((item) => item.name === name);
}

function singleDeclaration(native: NativeTypes, symbol: TsSymbol) {
  const declarations = resolvedAlias(native, symbol).declarations;
  const [declaration] = declarations;
  return declaration === undefined || declarations.length !== 1 ? undefined : declarationNode(native, declaration);
}

function resolvedAlias(native: NativeTypes, symbol: TsSymbol): TsSymbol {
  return (symbol.flags & native.sync.SymbolFlags.Alias) !== 0 ? native.checker.getAliasedSymbol(symbol) : symbol;
}

function firstParamType(params: readonly ESTree.ParamPattern[]): ESTree.TSType | undefined {
  const firstParam = params[0];
  if (firstParam === undefined) return undefined;
  const target = firstParam.type === "AssignmentPattern" ? firstParam.left : firstParam;
  if (target.type === "Identifier" || target.type === "ObjectPattern") {
    return target.typeAnnotation?.typeAnnotation;
  }
  return undefined;
}

function fcPropsType(id: ESTree.BindingIdentifier): ESTree.TSType | undefined {
  const typeNode = id.typeAnnotation?.typeAnnotation;
  if (
    typeNode === undefined ||
    typeNode.type !== "TSTypeReference" ||
    !isReactTypeName(typeNode.typeName, (name) => FC_TYPE_NAMES.has(name))
  ) {
    return undefined;
  }
  return typeNode.typeArguments?.params[0];
}

function unwrapComponentInit(init: ESTree.Expression | null): UnwrappedComponent | null {
  let current: Node | null = init;
  let forwardRefPropsType: ESTree.TSType | undefined;
  while (current !== null) {
    current = unwrapExpression(current);
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      return { fn: current, forwardRefPropsType };
    }
    if (current.type !== "CallExpression") return null;
    const kind = callWrapperKind(current.callee);
    if (kind === null) return null;
    if (kind === "forwardRef" && forwardRefPropsType === undefined) {
      forwardRefPropsType = current.typeArguments?.params[1];
    }
    const firstArg = current.arguments[0];
    if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
    current = firstArg;
  }
  return null;
}

function callWrapperKind(callee: Node): "memo" | "forwardRef" | null {
  const target = unwrapExpression(callee);
  if (target.type === "Identifier") {
    return target.name === "memo" || target.name === "forwardRef" ? target.name : null;
  }
  if (target.type === "MemberExpression") {
    const object = unwrapExpression(target.object);
    const property = getPropertyName(target);
    if (object.type === "Identifier" && object.name === "React" && (property === "memo" || property === "forwardRef")) {
      return property;
    }
  }
  return null;
}

function hasInspectableType(typeNode: ESTree.TSType | undefined): boolean {
  if (typeNode === undefined || isReadonlyWrapped(typeNode)) return false;
  if (typeNode.type === "TSTypeLiteral") return typeNode.members.length > 0;
  if (typeNode.type === "TSParenthesizedType") return hasInspectableType(typeNode.typeAnnotation);
  if (typeNode.type === "TSIntersectionType" || typeNode.type === "TSUnionType") {
    return typeNode.types.some(hasInspectableType);
  }
  if (typeNode.type !== "TSTypeReference") return false;
  if (isPropsWithChildren(typeNode.typeName)) {
    return hasInspectableType(typeNode.typeArguments?.params[0]);
  }
  return typeNode.typeName.type === "Identifier";
}

/** Base UI components can return an element without writing JSX, directly or via a local const. */
function returnsBaseUiElement(source: SourceCode, body: Node): boolean {
  if (!source.text.includes(BASE_UI_RENDER)) return false;
  if (body.type !== "BlockStatement") return isBaseUiElement(source, body);
  return body.body.some((statement) =>
    statement.type === "ReturnStatement" && statement.argument != null && isBaseUiElement(source, statement.argument));
}

function isBaseUiElement(source: SourceCode, expression: Node): boolean {
  let value = unwrapExpression(expression);
  if (value.type === "Identifier") {
    const local = stableConstInitializer(source, value);
    if (!local || enclosingFunction(local.declaration) !== enclosingFunction(value)) return false;
    value = unwrapExpression(local.value);
  }
  return value.type === "CallExpression" && isImportedCall(source, value, RENDER_HOOKS, RENDER_MODULES);
}

function containsJsx(node: Node | null | undefined, visitorKeys: VisitorKeys): boolean {
  if (node == null) return false;
  if (node.type === "JSXElement" || node.type === "JSXFragment") return true;
  return forEachAstChild(node, visitorKeys, (child) => containsJsx(child, visitorKeys));
}

function isReadonlyWrapped(typeNode: ESTree.TSType): boolean {
  return (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    typeNode.typeName.name === "Readonly"
  );
}

function isPropsWithChildren(typeName: ESTree.TSTypeName): boolean {
  return isReactTypeName(typeName, (name) => name === "PropsWithChildren");
}

function isReactTypeName(typeName: ESTree.TSTypeName, matches: (name: string) => boolean): boolean {
  if (typeName.type === "Identifier") return matches(typeName.name);
  return (
    typeName.type === "TSQualifiedName" &&
    typeName.left.type === "Identifier" &&
    typeName.left.name === "React" &&
    matches(typeName.right.name)
  );
}
