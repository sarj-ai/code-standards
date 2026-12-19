/**
 * @fileoverview no-time-derived-list-key — a timestamp is not a unique identity for a streamed list item.
 *
 * Two events can share a millisecond, and a replayed or reordered event keeps its time
 * while the item it replaces does not. A React `key` or a `Map` key built only from
 * `timestamp`, `time`, `created_at` or `Date.now()` then merges, drops or remounts rows in a live view.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, matchesAnyPattern, scopedFilename } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-time-derived-list-key";
const LIVE_SEGMENTS = ["feed", "stream", "streaming", "live", "realtime", "timeline", "log", "logs"] as const;
// Whole path segments only: `live/`, `live.tsx`, `live-feed/`, `live-feed.tsx`; never `delivery/`.
const DEFAULT_PATHS = LIVE_SEGMENTS.flatMap((segment) => [`**/${segment}/**`, `**/${segment}.*`, `**/${segment}-*`, `**/${segment}-*/**`]);
const DEFAULT_PATH_RE = /(?:^|\/)(?:feed|stream|streaming|live|realtime|timeline|logs?)(?:\/|\.|-[^/]*)/u;
const TIME_NAMES: ReadonlySet<string> = new Set([
  "timestamp", "timestampms", "time", "timems", "createdat", "createdon", "ts", "sentat", "receivedat", "occurredat", "updatedat",
  "starttime", "startedat", "endtime", "date.now", "gettime",
]);
// Matched on the written name, so the camel-case boundary survives: `eventId` and `event_id` are identities, `valid` is not.
const IDENTITY_NAME = /^(?:id|uuid|seq|sequence)$|[a-z0-9](?:Id|Uuid|Seq|Sequence)$|[_-](?:id|uuid|seq|sequence)$|[a-z0-9]ID$/u;

type Options = readonly [{ pathPatterns?: readonly string[] }];

function normalized(name: string): string {
  return name.replaceAll(/[_-]/gu, "").toLowerCase();
}

/** The names a key expression reads: identifiers and static member names, outside nested functions. */
function keyNames(node: Node, names: string[] = []): string[] {
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression") return names;
  if (node.type === "Identifier") names.push(node.name);
  if (node.type === "MemberExpression") {
    const property = getPropertyName(node);
    const object = unwrapExpression(node.object);
    if (property !== null) names.push(object.type === "Identifier" && object.name === "Date" ? `Date.${property}` : property);
    // The receiver of a member read (`i.timestamp`) is not a key part of its own; its own reads still count.
    if (object.type !== "Identifier") keyNames(object, names);
    return names;
  }
  forEachOwnAstChild(node, (child) => {
    keyNames(child, names);
  });
  return names;
}

function timeDerivedOnly(expression: Node): boolean {
  const names = keyNames(expression);
  return names.some((name) => TIME_NAMES.has(normalized(name))) && !names.some((name) => IDENTITY_NAME.test(name));
}

export default defineRule({
  meta: {
    defaultOptions: [{ pathPatterns: [...DEFAULT_PATHS] }],
    type: "problem",
    docs: { description: "Do not key a live list or a lookup map by a timestamp field alone.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        pathPatterns: {
          description: "Glob patterns, relative to the working directory, of the live-updating list modules to check.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noTimeDerivedKey: "This {{kind}} is built from a time field alone, so two events in the same instant collide and a replayed event keeps its old identity. Key by a stable event id or sequence number (a time may be added to it).",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;

    function isMapReceiver(node: Node): boolean {
      const receiver = unwrapExpression(node);
      if (receiver.type === "MemberExpression") return getPropertyName(receiver) === "current" && isMapReceiver(receiver.object);
      if (receiver.type !== "Identifier") return false;
      const definition = findVariable(sourceCode.getScope(receiver), receiver.name)?.defs[0];
      if (definition?.type === "Parameter") return isMapType(definition.name);
      if (definition?.node.type !== "VariableDeclarator") return false;
      return isMapType(definition.node.id) || isMapValue(definition.node.init);
    }

    function isMapType(binding: Node): boolean {
      const annotation = binding.type === "Identifier" ? binding.typeAnnotation : null;
      return annotation !== null && annotation !== undefined && /\b(?:Readonly|Weak)?Map\s*</u.test(sourceCode.getText(annotation));
    }

    function isMapValue(node: Node | null | undefined): boolean {
      const value = node === null || node === undefined ? null : unwrapExpression(node);
      if (value === null) return false;
      if (value.type === "NewExpression") return value.callee.type === "Identifier" && value.callee.name === "Map";
      return value.type === "CallExpression" && isMapValue(value.arguments[0]);
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const text = sourceCode.text;
        if (!text.includes("key") && !text.includes("set")) return false;
        const [options] = context.options as unknown as Options;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, text)) return false;
        const normalizedPath = scopedFilename(file).replace(/^\.\//u, "");
        const patterns = options.pathPatterns ?? DEFAULT_PATHS;
        if (patterns.length === DEFAULT_PATHS.length && patterns.every((pattern, index) => pattern === DEFAULT_PATHS[index])) {
          if (!DEFAULT_PATH_RE.test(normalizedPath)) return false;
          return matchesAnyPattern(normalizedPath, DEFAULT_PATHS);
        }
        return matchesAnyPattern(normalizedPath, patterns);
      },
      JSXAttribute(node: ESTree.JSXAttribute) {
        if (node.name.type !== "JSXIdentifier" || node.name.name !== "key" || node.value?.type !== "JSXExpressionContainer") return;
        const expression = node.value.expression;
        if (expression.type !== "JSXEmptyExpression" && timeDerivedOnly(expression)) {
          context.report({ node: expression, messageId: "noTimeDerivedKey", data: { kind: "React key" } });
        }
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        const [key] = node.arguments;
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "set" || key === undefined) return;
        if (timeDerivedOnly(key) && isMapReceiver(callee.object)) {
          context.report({ node: key, messageId: "noTimeDerivedKey", data: { kind: "map key" } });
        }
      },
    };
  },
});
