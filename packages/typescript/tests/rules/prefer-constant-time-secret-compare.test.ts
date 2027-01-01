// vitest: shared-module-graph
import rule from "../../src/rules/prefer-constant-time-secret-compare.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

RULE_TESTER.run("prefer-constant-time-secret-compare", rule, {
  valid: [
    "if (getEnvVar('NODE_ENV') === mode) { run(); }",
    "const token = getEnvVar('OPERATOR_TOKEN'); if (token === undefined) { fail(); }",
    "if (getEnvVar('VITE_GOOGLE_MAPS_API_KEY') === shown) { hide(); }",
    "if (getEnvVar('TOKEN_TYPE') === kind) { run(); }",
    "if (payload.iss !== getEnvVar('JWT_ISSUER')) { deny(); }",
    "if (header === getEnvVar('API_KEY_HEADER')) { run(); }",
    "if (getEnvVar('NEXT_PUBLIC_GOOGLE_MAPS_API_KEY') === shown) { hide(); }",
    "if (getEnvVar('EXAMPLE_TOKEN') === given) { warn(); }",
    "if (hasEnv('BASIC_AUTH_TOKEN') !== hasEnv('BASIC_AUTH_PASSWORD')) { fail(); }",
    "if (getEnvVar('READ_TOKEN') === getEnvVar('WRITE_TOKEN')) { warn(); }",
    "const reading = getEnvVar('READ_TOKEN'); const writing = getEnvVar('WRITE_TOKEN'); if (reading === writing) { warn(); }",
    "if (getEnvVar(name) === provided) { run(); }",
    "if (translate('OPERATOR_TOKEN') === label) { run(); }",
    { name: "dynamic credential-header names remain opaque", code: "function check(req: Request, expected: string, key: string) { const given = req.headers.get(key); return given === expected; }" },
    { name: "transformed credential is not inferred sensitive", code: "function check(req: Request, expected: string) { const given = isAllowed(req.headers.get('authorization')); return given === expected; }" },
    { name: "request reassignment invalidates header provenance", code: "function check(req: Request, expected: string) { req = model; const given = req.headers.get('authorization'); return given === expected; }" },
    { name: "similarly named custom NextRequest remains opaque", code: "import {NextRequest} from './model'; function check(req: NextRequest, expected: string) { const given = req.headers.get('authorization'); return given === expected; }" },
    { name: "ordinary request header is not a credential", code: "function check(req: Request, expected: string) { const given = req.headers.get('accept'); return given === expected; }" },
    { name: "custom header-like object remains opaque", code: "function check(req, expected) { const given = req.headers.get('x-webhook-secret'); return given === expected; }" },
    { name: "reassigned generic credential alias remains opaque", code: "function check(req: Request, expected: string) { let given = req.headers.get('authorization'); given = label; return given === expected; }" },
    { name: "credential alias presence checks remain valid", code: "function check(req: Request) { const given = req.headers.get('authorization'); return given !== null; }" },
    { name: "credential metadata header remains valid", code: "function check(req: Request, expected: string) { const given = req.headers.get('x-token-type'); return given === expected; }" },
    { name: "locally shadowed Request annotation remains opaque", code: "type Request = {headers: {get(key: string): string}}; function check(req: Request, expected: string) { const given = req.headers.get('authorization'); return given === expected; }" },

    ...[
      "type Headers = Map<string, string>; function check(headers: Headers, expected: string) { return headers.get('authorization') === expected; }",
      "function check(headers: Map<string, string>, expected: string) { return headers.get('authorization') === expected; }",
      "function check(headers: Headers, expected: string) { return headers.get('accept') === expected; }",
      "function check(headers: Headers) { return headers.get('authorization') === null; }",
      "function check(headers: Headers, expected: string) { headers = model; return headers.get('authorization') === expected; }",
      "function check(req, expected: string) { const headers = req.headers; return headers.get('authorization') === expected; }",
      "const isSelected = (label: string, title: string) => label === `Bearer ${title}`;",
    ].map((code) => ({ code })),

    { name: "ordinary template header names remain public", code: 'function check(req: Request, expected: string) { return req.headers.get(`accept`) === expected; }' },
    { name: "interpolated credential header names remain opaque", code: 'function check(req: Request, expected: string, suffix: string) { return req.headers.get(`x-webhook-${suffix}`) === expected; }' },
    { name: "computed credential reads on arbitrary objects remain opaque", code: 'function check(req, expected) { return req.headers["get"](`x-webhook-secret`) === expected; }' },
    { name: "unresolved computed header methods remain opaque", code: 'function check(req: Request, expected: string, method: string) { return req.headers[method](`x-webhook-secret`) === expected; }' },

    { name: "does not confuse parser-token identity with authentication", code: "if (firstToken === lastToken || token !== startToken || currentToken !== finalToken) advance();" },
    { name: "does not confuse token navigation metadata with secret bytes", code: "if (firstTokenLine === secondTokenLine || tokenBefore === commentList[index - 1]) advance();" },
    { name: "leaves ambiguous token names to typed or domain-specific analysis", code: "if (token === expectedToken) consume();" },
    { name: "public no-match example", filename: "src/auth.ts", code: "if (await constantTimeEqual(presentedAccessToken, expectedAccessToken)) { allow(); }" },
    {
      name: "allows identity checks against a camelCase marker ending in Token",
      code: "if (options.queryFn === skipToken) { options.enabled = false; }",
    },
    {
      name: "allows nested identity checks against skipToken",
      code: "const disabled = defaultedOptions.queryFn === skipToken;",
    },
    {
      name: "allows identity checks against other marker prefixes",
      code: "if (value !== emptyToken) { use(value); }",
    },

    { code: "if (token === null) { deny(); }" },
    { code: "if (token !== undefined) { use(token); }" },
    { code: "if (apiKey == null) { deny(); }" },
    { code: "if (secret.length === 0) { deny(); }" },

    { code: 'if (tokenType === "Bearer") { parse(); }' },
    { code: 'if (scheme === "bearer") { parse(); }' },
    { code: "if (token === TOKEN_SENTINEL) { deny(); }" },
    { code: "if (secret === Sentinels.EMPTY_SECRET) { deny(); }" },
    {
      name: "allows a secret-shaped value compared with a public named constant",
      code: "if (token === TOKEN_TYPE_SYSTEM) { deny(); }",
    },
    { code: "if (grant === `client_credentials`) { deny(); }" },

    { code: "if (tokenType === other.tokenType) { merge(); }" },
    { code: "if (credentialKind === expectedKind) { merge(); }" },
    { code: "if (tokenName === other.tokenName) { merge(); }" },
    { code: "if (apiKeyId === row.apiKeyId) { merge(); }" },
    { code: "if (secretId === row.secretId) { merge(); }" },

    { code: "if (isTokenValid === wasTokenValid) { skip(); }" },
    { code: "if (hasSecret === other.hasSecret) { skip(); }" },

    { code: "if (tokenCount === previousTokenCount) { skip(); }" },
    { code: "if (promptTokens === completionTokens) { skip(); }" },
    { code: "if (passwordEnabled === other.passwordEnabled) { skip(); }" },

    { code: "if (contentHash === previousHash) { skip(); }" },
    { code: "if (fileDigest === cachedDigest) { skip(); }" },

    { code: "if (userId === other.userId) { merge(); }" },
    { code: "if (keyboardEvent === lastEvent) { skip(); }" },
    { code: "if (publicKey === other.publicKey) { skip(); }" },

    { code: "if (member.type !== AST_NODE_TYPES.TSPropertySignature) { return null; }" },
    { name: "allows an as-const value-map member", code: 'const MessageType = { TOKEN_REFRESH_REQUEST: "token_refresh_request" } as const; if (selected === MessageType.TOKEN_REFRESH_REQUEST) { render(); }' },
    { name: "allows an enum member", code: 'enum Kind { ACCESS_TOKEN_ISSUED = "issued" } if (event.kind === Kind.ACCESS_TOKEN_ISSUED) { render(); }' },
    { name: "allows an imported PascalCase enum member", code: 'import { Topic } from "./types"; if (topic === Topic.SESSION_TOKEN_EXPIRED) { render(); }' },

    { code: "if (token > other.token) { sort(); }" },

    { code: "if (config[name] === other[name]) { merge(); }" },

    {
      code: 'if (result.apiKey === "known-fixture") { pass(); }',
      filename: "/repo/src/auth.test.ts",
    },
    {
      name: "allows secret comparisons in test files",
      code: 'if (result.apiKey === candidate) { pass(); }',
      filename: "/repo/test/auth-helpers.ts",
    },
  ],
  invalid: [
    { name: "imported NextRequest alias proves credential provenance", code: "import {NextRequest as Incoming} from 'next/server'; function check(req: Incoming, expected: string) { const given = req.headers.get('authorization'); return given === expected; }", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    ...[
      "function check(headers: Headers, devToken: string) { return headers.get('authorization') === `Bearer ${devToken}`; }",
      "function check(headers: Headers, expected: string) { const given = headers.get('x-api-key'); return given !== expected; }",
      "function check(req: Request, expected: string) { const headers = req.headers; return headers.get('authorization') === expected; }",
    ].map((code) => ({ code, errors: [{ messageId: "preferConstantTimeSecretCompare" }] })),
    { name: "constructed native Request proves credential provenance", code: "const req = new Request('/items'); const given = req.headers.get('authorization'); given === expected;", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    { name: "uppercase generic alias retains credential provenance", code: "function check(req: Request, expected: string) { const RECEIVED = req.headers.get('authorization'); return RECEIVED === expected; }", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    { name: "configuration secret survives a generic stable alias", code: "const expected = process.env.INTERNAL_AUTH_TOKEN; supplied === expected;", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    { name: "explicit credential header survives generic local names", code: "function check(req: Request, expected: string) { const given = req.headers.get('x-webhook-secret'); return given === expected; }", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    { name: "authorization credential survives a stable alias", code: "function check(req: Request, expected: string) { const given = req.headers.get('authorization'); const candidate = given; return candidate !== expected; }", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    { name: "credential header fallback preserves credential provenance", code: "function check(req: Request, expected: string) { const given = req.headers.get('x-api-key') ?? new URL(req.url).searchParams.get('key'); return given === expected; }", errors: [{messageId: "preferConstantTimeSecretCompare"}] },
    { name: "direct credential header comparison is checked", code: "function check(req: Request, expected: string) { return req.headers.get('authorization') === expected; }", errors: [{messageId: "preferConstantTimeSecretCompare"}] },

    { name: "retains credential provenance from a no-substitution template header", code: 'function check(req: Request, expected: string) { const given = req.headers.get(`x-webhook-secret`); return given === expected; }', errors: [{ messageId: "preferConstantTimeSecretCompare" }] },
    { name: "retains credential provenance through a const header assertion", code: 'function check(req: Request, expected: string) { const given = req.headers.get(("x-webhook-secret" as const)); return given === expected; }', errors: [{ messageId: "preferConstantTimeSecretCompare" }] },
    { name: "recognizes static computed native header access", code: 'function check(req: Request, expected: string) { return req["headers"]["get"](`x-webhook-secret`) === expected; }', errors: [{ messageId: "preferConstantTimeSecretCompare" }] },

    { name: "public match example", filename: "src/auth.ts", code: "if (presentedAccessToken === expectedAccessToken) { allow(); }", errors: [{ messageId: "preferConstantTimeSecretCompare" }] },

    {
      name: "requires a runtime-supported primitive without prescribing a nonexistent WebCrypto method",
      code: "if (req.headers.apiKey === env.apiKey) { allow(); }",
      errors: [
        {
          message:
            "`===` on secret-like `apiKey` is not guaranteed constant-time. Use a constant-time comparison primitive supported by the target runtime and handle its input-length requirements.",
        },
      ],
    },

    {
      code: "if (presented === expectedAccessToken) { await next(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (token === env.INTERNAL_ADMIN_TOKEN) { await next(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "if (sig !== env.SLACK_SIGNING_SECRET) { return unauthorized(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "if (key === process.env.ASHBY_API_KEY) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "const { INTERNAL_ADMIN_TOKEN } = env; if (token === INTERNAL_ADMIN_TOKEN) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      name: "a local map of runtime secrets is not a value map",
      code: "const Config = { ADMIN_TOKEN: process.env.ADMIN_TOKEN }; if (token === Config.ADMIN_TOKEN) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "if (header !== `Bearer ${env.internalAdminToken}`) { return unauthorized(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (signature !== computed) { return reject(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "if (expectedHmac === receivedHmac) { accept(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (req.apiKey === env.apiKey) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "if (user.passwordHash === candidateHash) { login(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (token == suppliedAccessToken) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
    {
      code: "if (clientSecret != storedSecret) { deny(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (api_key === presented_key) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (jwt === cachedJwt) { reuse(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (validToken === presentedAccessToken) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      code: "if (tokenHash === storedTokenHash) { allow(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },

    {
      name: "a token read from the environment through a const",
      code: "const configured = getEnvVar('OPERATOR_TOKEN'); if (configured !== undefined) { allow(provided === configured); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare", data: { operator: "===", name: "configured" } }],
    },
    {
      name: "an environment reader on an object",
      code: "if (provided !== config.readEnv('WEBHOOK_TOKEN')) { deny(); }",
      errors: [{ messageId: "preferConstantTimeSecretCompare" }],
    },
  ],
});
