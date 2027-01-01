/** @fileoverview no-redundant-cloudflare-env-read — report a variable that is read from `process.env` and again from the Cloudflare context. */

import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isTestFile } from "../utils/paths.js";
import { enclosingFunction, isConstDeclaration, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticString } from "../utils/static-string.js";

const NAME = "no-redundant-cloudflare-env-read";
const ADAPTER = "@opennextjs/cloudflare";
const CONTEXT_GETTER = "getCloudflareContext";
/** With this call in the Next config, `next dev` has a context, and it holds the values of `.dev.vars`, which `process.env` lacks. */
const DEV_SETUP = "initOpenNextCloudflareForDev";
/** Next.js replaces these reads with the value at build time, so the Worker's own value can differ. */
const BUILD_VALUE = /^(?:NEXT_PUBLIC_|NODE_ENV$)/u;
const NEXT_CONFIGS = ["ts", "mts", "js", "mjs", "cjs"].map(extension => `next.config.${extension}`);

/** A variable's fixed name, or the binding that holds it. */
type Key = string | TsVariable;

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Read Worker variables from `process.env` only, not again from the Cloudflare context.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      secondRead:
        "This second read never finds more than `process.env` does: the adapter copies every string variable and secret into `process.env`, and `next dev` has no Cloudflare context here. Delete it and its `try`.",
    },
  },
  createOnce(context) {
    let processReads = new Map<Node | null, Set<Key>>();
    let contextReads: { readonly node: Node; readonly key: Key; readonly owner: Node | null }[] = [];

    return {
      before(): boolean | void {
        processReads = new Map();
        contextReads = [];
        const { text } = context.sourceCode;
        if (!text.includes(CONTEXT_GETTER) || !text.includes("process") || isTestFile(context.filename) || !lacksDevSetup(context.filename)) return false;
      },
      MemberExpression(node): void {
        const source = context.sourceCode;
        const object = unwrapChain(node.object);
        const fromProcess = isProcessEnv(object, source);
        if (!fromProcess && !isContextPart(object, "env", source)) return;
        const key = keyOf(node, source);
        if (key === null || writtenMember(node)) return;
        const owner = enclosingFunction(node);
        if (!fromProcess) {
          contextReads.push({ node, key, owner });
          return;
        }
        const keys = processReads.get(owner) ?? new Set();
        processReads.set(owner, keys.add(key));
      },
      "Program:exit"(): void {
        const reported = new Map<Node | null, Set<Key>>();
        for (const { node, key, owner } of contextReads) {
          const keys = reported.get(owner) ?? new Set();
          if (keys.has(key) || processReads.get(owner)?.has(key) !== true) continue;
          reported.set(owner, keys.add(key));
          context.report({ node, messageId: "secondRead" });
        }
      },
    };
  },
});

function lacksDevSetup(filename: string): boolean {
  for (let directory = dirname(resolve(filename)); ; directory = dirname(directory)) {
    const config = NEXT_CONFIGS.map(name => join(directory, name)).find(path => existsSync(path));
    if (config !== undefined) return !readFileSync(config, "utf8").includes(DEV_SETUP);
    if (existsSync(join(directory, "package.json")) || directory === dirname(directory)) return false;
  }
}

function keyOf(node: ESTree.MemberExpression, source: SourceCode): Key | null {
  const name = getPropertyName(node);
  if (name !== null) return BUILD_VALUE.test(name) ? null : name;
  if (!node.computed) return null;
  const property = unwrapChain(node.property);
  if (property.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(property), property.name);
  return variable !== null && stableValueBinding(variable) ? variable : null;
}

function isProcessEnv(node: Node, source: SourceCode): boolean {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "env") return false;
  const object = unwrapChain(node.object);
  return object.type === "Identifier" && object.name === "process" &&
    (isUnshadowedGlobal(source, object) || /^(?:node:)?process$/u.test(importOf(object, source)?.module ?? ""));
}

function isContextPart(node: Node, part: "env" | typeof CONTEXT_GETTER, source: SourceCode): boolean {
  const isOwner = part === "env" ? isCloudflareContext : isAdapter;
  const value = unwrapChain(node);
  if (value.type === "MemberExpression") return getPropertyName(value) === part && isOwner(value.object, source);
  if (value.type !== "Identifier") return false;
  const imported = importOf(value, source);
  if (imported !== null) return part === CONTEXT_GETTER && imported.module === ADAPTER && imported.name === part;
  const constant = constantOf(value, source);
  if (constant === null) return false;
  if (constant.property === null) return isContextPart(constant.value, part, source);
  return constant.property === part && isOwner(constant.value, source);
}

function isCloudflareContext(node: Node, source: SourceCode): boolean {
  const value = unwrapChain(node);
  // A call with arguments may be `{ async: true }`, which finds a context in `next dev` without the setup.
  if (value.type === "CallExpression") return value.arguments.length === 0 && isContextPart(value.callee, CONTEXT_GETTER, source);
  return followsConstant(value, source, isCloudflareContext);
}

function isAdapter(node: Node, source: SourceCode): boolean {
  const value = unwrapChain(node);
  if (value.type === "AwaitExpression") {
    const loaded = unwrapChain(value.argument);
    return loaded.type === "ImportExpression" && staticString(loaded.source) === ADAPTER;
  }
  if (value.type === "CallExpression") {
    const callee = unwrapChain(value.callee);
    return callee.type === "Identifier" && callee.name === "require" && isUnshadowedGlobal(source, callee) &&
      staticString(value.arguments[0]) === ADAPTER;
  }
  const imported = value.type === "Identifier" ? importOf(value, source) : null;
  return imported === null ? followsConstant(value, source, isAdapter) : imported.module === ADAPTER && imported.name === "*";
}

function followsConstant(node: Node, source: SourceCode, matches: (value: Node, source: SourceCode) => boolean): boolean {
  const constant = node.type === "Identifier" ? constantOf(node, source) : null;
  return constant !== null && constant.property === null && matches(constant.value, source);
}

interface Import {
  readonly module: string;
  /** The exported name, or `*` for the whole module. */
  readonly name: string;
}

function importOf(node: Identifier, source: SourceCode): Import | null {
  const [definition] = findVariable(source.getScope(node), node.name)?.defs ?? [];
  if (definition?.type !== "ImportBinding" || definition.parent?.type !== "ImportDeclaration") return null;
  const module = definition.parent.source.value;
  return { module, name: definition.node.type === "ImportSpecifier" ? importSpecifierName(definition.node) : "*" };
}

interface Constant {
  readonly value: Node;
  /** The property that the declaration takes from the value, or null for the whole value. */
  readonly property: string | null;
}

function constantOf(node: Identifier, source: SourceCode): Constant | null {
  const variable = findVariable(source.getScope(node), node.name);
  const [definition] = variable?.defs ?? [];
  if (variable?.defs.length !== 1 || definition?.type !== "Variable" || !isConstDeclaration(definition.parent ?? null)) return null;
  const declarator = definition.node;
  if (declarator.type !== "VariableDeclarator" || declarator.init === null || declarator.range[1] > node.range[0]) return null;
  if (declarator.id.type === "Identifier") return { value: declarator.init, property: null };
  if (declarator.id.type !== "ObjectPattern") return null;
  for (const property of declarator.id.properties) {
    if (property.type === "Property" && property.value.type === "Identifier" && property.value.name === node.name) {
      return { value: declarator.init, property: getPropertyName(property) };
    }
  }
  return null;
}
