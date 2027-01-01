/** @fileoverview route-declares-access — Documentation and executable examples of the route-declares-access rule. */

import type { RuleDocumentation } from "../documentation.js";

export const ROUTE_DECLARES_ACCESS_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare the access policy for a Hono HTTP route at the registration boundary.",
  rationale: "A visible authentication or public-access decision lets reviewers verify a route's intended audience without tracing unrelated middleware.",
  remediation: "Apply the service's authentication middleware to the route or an applicable router prefix. Use a configured public-route marker when the endpoint is intentionally public.",
  category: "security",
  limitations: [
    "Checks concrete literal paths passed to get, head, post, put, patch or delete on locally proven Hono routers. Recognizes the named hono basic-auth, bearer-auth and jwt imports and imported markers configured with the markers option. The defaults are publicRoute, requireAccessUser and requireAdmin.",
    "An earlier use call covering the path on the same local router and in the same statement block can supply the declaration. This includes inline middleware with a visible branch that returns a response before using next. A middleware declared by name in the same file counts, here and on the route, when such a branch answers 401 or 403. Wildcard route registrations, mounted parents, OpenAPI, other frameworks and access checks inside a route handler require separate review.",
  ],
  examples: [
    { id: "implicit-policy", title: "Make an endpoint's access decision explicit", outcome: "match", files: [{ path: "src/routes.ts", source: "import { Hono } from 'hono'; const api = new Hono(); api.post('/items', createItem);" }], focusPath: "src/routes.ts", expectedCount: 1, public: true },
    { id: "public-policy", title: "Mark an intentionally public route", outcome: "no-match", files: [{ path: "src/routes.ts", source: "import { Hono } from 'hono'; import { publicRoute } from './access.js'; const api = new Hono(); api.get('/health', publicRoute, health);" }], focusPath: "src/routes.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
