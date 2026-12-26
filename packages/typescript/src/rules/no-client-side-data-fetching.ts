/**
 * @fileoverview no-client-side-data-fetching — fetching in `useEffect` is a render -> effect -> fetch -> re-render waterfall with no server cache.
 *
 * Port of the 18.x `no-client-side-data-fetching` rule. The rule is untyped, so the port
 * covers all of it.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-client-side-data-fetching";

const FETCH_LIBS: ReadonlySet<string> = new Set(["axios", "ky", "superagent"]);
const GLOBAL_FETCH_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);

const HTTP_METHOD_NAMES: ReadonlySet<string> = new Set([
  "get",
  "post",
  "put",
  "delete",
  "patch",
  "request",
  "head",
  "options",
]);

// Matched against whole path SEGMENTS (split on `/` and `.`), never as raw
// substrings — otherwise `/api/login` ("log"), `/blog` ("log"), `/api/events`
// ("event"), `/catalog` ("log"), and `/api/shipping` ("ping") would be wrongly
// exempted.
const ANALYTICS_SEGMENTS: ReadonlySet<string> = new Set([
  "analytics",
  "telemetry",
  "track",
  "log",
  "ping",
  "beacon",
  "metrics",
  "event",
]);

function isEffectHookCall(node: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(node.callee);

  // useEffect(...) / useLayoutEffect(...)
  if (callee.type === "Identifier") {
    return callee.name === "useEffect" || callee.name === "useLayoutEffect";
  }

  // React.useEffect(...) / React.useLayoutEffect(...) (dot or static bracket access)
  if (callee.type === "MemberExpression") {
    const object = unwrapExpression(callee.object);
    if (object.type === "Identifier" && object.name === "React") {
      const property = getPropertyName(callee);
      return property === "useEffect" || property === "useLayoutEffect";
    }
  }

  return false;
}

export function isFetchCall(node: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(node.callee);
  if (callee.type === "MemberExpression") {
    if (isGlobalFetchMember(callee)) return isGetRequest(node.arguments[1]);
    return isFetchLibraryMethod(callee);
  }
  if (callee.type !== "Identifier") return false;
  if (callee.name === "fetch") return isGetRequest(node.arguments[1]);
  // axios(config) / ky(config) — treat as request unless method is explicitly non-GET.
  if (callee.name === "axios" || callee.name === "ky") {
    const [first, second] = node.arguments;
    const unwrappedFirst = first === undefined ? undefined : unwrapExpression(first);
    return isGetRequest(unwrappedFirst?.type === "ObjectExpression" ? unwrappedFirst : second);
  }
  return false;
}

function isGlobalFetchMember(callee: ESTree.MemberExpression): boolean {
  const object = unwrapExpression(callee.object);
  return (
    object.type === "Identifier" &&
    GLOBAL_FETCH_RECEIVERS.has(object.name) &&
    getPropertyName(callee) === "fetch"
  );
}

// axios.get(...), ky.post(...), superagent.delete(...), ... Only actual HTTP
// method calls — NOT `axios.create`, `axios.defaults`, `axios.interceptors`,
// `axios.isAxiosError`, etc.
function isFetchLibraryMethod(callee: ESTree.MemberExpression): boolean {
  const object = unwrapExpression(callee.object);
  const property = getPropertyName(callee);
  return (
    object.type === "Identifier" &&
    FETCH_LIBS.has(object.name) &&
    property !== null &&
    HTTP_METHOD_NAMES.has(property)
  );
}

/** Whether a request's options leave the method GET: no options object, no static method, or an explicit GET. */
export function isGetRequest(options: Node | undefined): boolean {
  if (options === undefined) return true;
  const method = readMethodProperty(options);
  return method === null || method === "GET";
}

function readMethodProperty(options: Node): string | null {
  const unwrapped = unwrapExpression(options);
  if (unwrapped.type !== "ObjectExpression") return null;
  const property = unwrapped.properties.find(
    (prop) => prop.type === "Property" && getPropertyName(prop) === "method",
  );
  if (property?.type !== "Property") return null;
  const value = staticString(property.value);
  return value === null ? null : value.toUpperCase();
}

export function isAnalyticsCall(node: ESTree.CallExpression): boolean {
  const url = extractUrlString(node).toLowerCase();
  if (url === "") return false;
  // Split into path segments and file-extension parts; exempt only when a
  // WHOLE segment is a known analytics keyword.
  return url
    .split(/[/.]/)
    .some((segment) => ANALYTICS_SEGMENTS.has(segment));
}

function extractUrlString(node: ESTree.CallExpression): string {
  const firstArg = node.arguments[0];
  if (!firstArg) return "";

  if (
    firstArg.type === "Literal" &&
    typeof firstArg.value === "string"
  ) {
    return firstArg.value;
  }
  if (firstArg.type === "TemplateLiteral") {
    return firstArg.quasis.map((q) => q.value.cooked).join("");
  }
  if (firstArg.type === "Identifier") {
    return firstArg.name;
  }
  return "";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Disallow direct data fetching inside `useEffect` or `useLayoutEffect`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noClientFetch:
        "Don't fetch inside useEffect or useLayoutEffect: the request only starts after the first render, and an old answer can replace a newer one. Load the data in a server component, or with `useQuery`. A Server Action is for writes; calling one here has the same problem.",
    },
  },
  createOnce(context) {
    let effectDepth = 0;
    return {
      before() {
        effectDepth = 0;
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (isEffectHookCall(node)) {
          effectDepth += 1;
          return;
        }
        if (effectDepth === 0 || !isFetchCall(node) || isAnalyticsCall(node)) return;
        context.report({ node, messageId: "noClientFetch" });
      },
      "CallExpression:exit"(node: ESTree.CallExpression): void {
        if (isEffectHookCall(node)) {
          effectDepth -= 1;
        }
      },
    };
  },
});
