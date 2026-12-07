// vitest: shared-module-graph
import { REQUIRE_JWT_LIFETIME_DOCUMENTATION } from "../../src/docs/require-jwt-lifetime.js";
import rule from "../../src/rules/require-jwt-lifetime.js";
import { ruleTester } from "./_tester.js";

const TESTER = ruleTester();
TESTER.run("require-jwt-lifetime", rule, {
  valid: [
    REQUIRE_JWT_LIFETIME_DOCUMENTATION.examples[1].files[0].source,
    "import { jwtVerify } from 'jose'; async function claims(token, keys) { const { payload } = await jwtVerify(token, keys, { requiredClaims: ['exp'] }); return payload.sub; }",
    "import { jwtVerify } from 'jose'; const verify = (token, key) => jwtVerify(token, key, { maxTokenAge: 0 });",
    "import { jwtVerify } from 'jose'; const verify = (token, key) => jwtVerify(token, key, { maxTokenAge: -1 });",
    "import { jwtVerify } from 'jose'; const verify = (token, key) => jwtVerify(token, key, { maxTokenAge: '1h' });",
    "import { jwtVerify } from 'jose'; function verify(token, key, options) { return jwtVerify(token, key, options); }",
    "import { jwtVerify } from 'jose'; function verify(token, key, options) { return jwtVerify(token, key, { ...options }); }",
    "import { jwtVerify } from 'jose'; jwtVerify(token, key, { requiredClaims });",
    "import { jwtVerify } from 'jose'; jwtVerify(...args);",
    "import { jwtVerify } from './custom.js'; const verify = (token, key) => jwtVerify(token, key);",
    "import { jwtVerify } from 'jose'; function check(jwtVerify) { return jwtVerify(token, key); }",
    "import type { jwtVerify } from 'jose'; jwtVerify(token, key);",
    { code: "import { jwtVerify } from 'jose'; jwtVerify(token, key);", filename: "/repo/src/auth.test.ts" },
  ],
  invalid: [
    REQUIRE_JWT_LIFETIME_DOCUMENTATION.examples[0].files[0].source,
    "import { jwtVerify } from 'jose'; async function user(token, keys) { const { payload } = await jwtVerify(token, keys, { audience: 'a', issuer: 'i' }); return { email: String(payload['email']) }; }",
    "import { jwtVerify } from 'jose'; async function verify(token, key) { const result = await jwtVerify(token, key, { issuer }); return result.payload; }",
    "import { jwtVerify } from 'jose'; jwtVerify(token, key);",
    "import { jwtVerify } from 'jose'; const verify = (token, key) => jwtVerify(token, key, { requiredClaims: ['iss'] });",
    "import { jwtVerify as verify } from 'jose'; const load = async (token, key) => await verify(token, key, { issuer: 'app' });",
    "import * as jose from 'jose'; const verify = (token, key) => jose.jwtVerify(token, key, {});",
    "import { jwtVerify } from 'jose'; jwtVerify(token, key, { requiredClaims: ['exp'], ['requiredClaims']: ['iat'] });",
  ].map(code => ({ code, errors: [{ messageId: "lifetime" as const }] })),
});
