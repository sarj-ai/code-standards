/** @fileoverview no-ignored-max-duration — report a Next.js time limit that the Cloudflare adapter never applies. */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { scopedFilename } from "../utils/paths.js";

const NAME = "no-ignored-max-duration";
/** The files whose segment config Next.js reads. It makes no routes from folders that start with an underscore. */
const SEGMENT_FILE = /(?:^|\/)app\/(?:[^_/][^/]*\/)*(?:layout|page|route)\.[jt]sx?$/u;
const CLOUDFLARE_ADAPTER: ReadonlySet<string> = new Set(["@opennextjs/cloudflare"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not rely on `maxDuration` in a Next.js app that runs on Cloudflare Workers.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      ignoredLimit:
        "Nothing stops this route after `maxDuration`: the Cloudflare adapter ignores it. Limit the slow call itself, for example with `signal: AbortSignal.timeout(ms)`, then delete this export.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!SEGMENT_FILE.test(scopedFilename(context)) || !declaresPackage(context.filename, CLOUDFLARE_ADAPTER)) return false;
      },
      ExportNamedDeclaration(statement): void {
        if (statement.parent.type !== "Program" || statement.declaration?.type !== "VariableDeclaration") return;
        for (const { id } of statement.declaration.declarations) {
          if (id.type === "Identifier" && id.name === "maxDuration") context.report({ node: id, messageId: "ignoredLimit" });
        }
      },
    };
  },
});
