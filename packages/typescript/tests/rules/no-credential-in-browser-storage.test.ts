// vitest: shared-module-graph
import rule from "../../src/rules/no-credential-in-browser-storage.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-credential-in-browser-storage", rule, {
  valid: [
    "localStorage.setItem('accessToken', '');",
    "localStorage.accessToken = '';",
    "document.cookie = 'accessToken=; Max-Age=0; Path=/';",
    "document.cookie = `accessToken=; Path=${path}`;",
    "document.cookie = 'accessToken=; Path=' + path;",
    "document.cookie = 'accessToken=old; Max-Age=0; Path=/';",
    "document.cookie = 'accessToken=old; max-age=-1; Path=/';",
    "document.cookie = 'accessToken=old; Max-Age=100; Max-Age=0';",
    { name: "invalid later age retains deletion", code: "document.cookie = 'accessToken=old; Max-Age=0; Max-Age=invalid';" },
    { name: "invalid signed age retains deletion", code: "document.cookie = 'accessToken=old; Max-Age=-1; Max-Age=+0';" },
    { name: "ASCII whitespace permits deletion", code: "document.cookie = 'accessToken=old; Max-Age= \\t0\\t ';" },
    { name: "invalid Unicode age retains prior deletion", code: "document.cookie = 'accessToken=old; Max-Age=0; Max-Age=\\u00a00';" },
    { name: "invalid Unicode attribute retains prior deletion", code: "document.cookie = 'accessToken=old; Max-Age=0; \\u00a0Max-Age=100';" },
    "localStorage.setItem('theme', 'dark');",
    "localStorage.setItem('nextPageToken', cursor);",
    "sessionStorage.setItem('tokenExpiresAt', String(expiry));",
    "localStorage.setItem('passwordHint', hint);",
    "sessionStorage.setItem('tokenCount', String(count));",
    "localStorage.setItem(key, token);",
    "const localStorage = new Map(); localStorage.setItem('token', value);",
    "document.cookie = `locale=${locale}; path=/`;",
    "cache.setItem('accessToken', token);",
    "const page = localStorage.getItem('authToken');",
    "localStorage.removeItem('authToken');",
    "localStorage.lastVisited = Date.now();",
    { name: "server-cookie", filename: "src/theme.ts", code: "localStorage.setItem(\"sidebar-collapsed\", \"true\");\n" },
    {
      name: "Next.js server cookieStore from cookies() is shadowed and excluded",
      code: "async function save(token: string) { const cookieStore = await cookies(); cookieStore.set('access_token', token, { httpOnly: true, secure: true }); }",
    },
    {
      name: "Next.js server cookieStore object overload is shadowed and excluded",
      code: "async function save(token: string) { const cookieStore = await cookies(); cookieStore.set({ name: 'session_token', value: token, httpOnly: true }); }",
    },
    {
      name: "parameter named cookieStore is excluded",
      code: "function save(cookieStore: { set(name: string, value: string): void }, token: string) { cookieStore.set('access_token', token); }",
    },
    {
      name: "browser cookieStore non-credential preference is allowed",
      code: "await cookieStore.set({ name: 'page_limit', value: '25', path: '/', sameSite: 'lax' });",
    },
    {
      name: "browser cookieStore clearing with empty value is allowed",
      code: "await cookieStore.set('access_token', '');",
    },
    {
      name: "browser cookieStore object clearing with empty value is allowed",
      code: "await cookieStore.set({ name: 'access_token', value: '' });",
    },
    {
      name: "browser cookieStore object clearing with epoch-zero expiry is allowed",
      code: "await cookieStore.set({ name: 'access_token', value: 'old', expires: 0 });",
    },
    {
      name: "browser cookieStore object clearing with Date(0) expiry is allowed",
      code: "await cookieStore.set({ name: 'access_token', value: 'old', expires: new Date(0) });",
    },
    {
      name: "reassigned storage variable is not followed",
      code: "let store: Storage | Map<string, string> = localStorage; store = new Map(); store.setItem('accessToken', token);",
    },
    {
      name: "Object.assign clearing with empty value is allowed",
      code: "Object.assign(localStorage, { accessToken: '' });",
    },
    {
      name: "Reflect.set clearing with empty value is allowed",
      code: "Reflect.set(localStorage, 'accessToken', '');",
    },
    {
      name: "shadowed Reflect is ignored",
      code: "const Reflect = { set: () => true }; Reflect.set(localStorage, 'accessToken', token);",
    },
    {
      name: "destructured from non-global object is ignored",
      code: "const { localStorage: ls } = createMemoryHost(); ls.setItem('accessToken', token);",
    },
    {
      name: "const epoch expiry clears cookieStore write",
      code: "const EPOCH = 0; await cookieStore.set({ name: 'access_token', value: 'old', expires: EPOCH });",
    },
    {
      name: "const Date(0) expiry clears cookieStore write",
      code: "const EPOCH = new Date(0); await cookieStore.set({ name: 'access_token', value: 'old', expires: EPOCH });",
    },
    {
      name: "mutated const cookieStore options object is not assumed immutable",
      code: "const opts = { name: 'access_token', value: 'old' }; opts.expires = 0; await cookieStore.set(opts);",
    },
    {
      name: "Object.assign duplicate key overridden to empty string is allowed",
      code: "const KEY = 'accessToken'; Object.assign(localStorage, { accessToken: token, [KEY]: '' });",
    },
    {
      name: "mutated const payload for Object.assign is not assumed immutable",
      code: "const payload = { accessToken: token }; payload.accessToken = ''; Object.assign(localStorage, payload);",
    },
    {
      name: "Object.assign clearing document.cookie is allowed",
      code: "Object.assign(document, { cookie: 'access_token=; Max-Age=0; Path=/' });",
    },
  ],
  invalid: [
    { name: "Unicode whitespace is a nonempty cookie value", code: "document.cookie = 'accessToken=\\u00a0';", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    { name: "Unicode whitespace does not normalize an age", code: "document.cookie = 'accessToken=live; Max-Age=\\u00a00';", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    { name: "Unicode whitespace does not normalize an attribute name", code: "document.cookie = 'accessToken=live; \\u00a0Max-Age=0';", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    { code: "document.cookie = 'accessToken=live; Max-Age=0; Max-Age=100';", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    { code: "document.cookie = 'accessToken=' + token;", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    { code: "document.cookie = 'accessToken=live; Max-Age=0; ' + attributes;", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    { code: "localStorage.accessToken += '';", errors: [{ messageId: "noCredentialInBrowserStorage" }] },
    {
      code: "window.localStorage.setItem('authToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "authToken" } }],
    },
    {
      code: "const KEY = 'refresh_token'; sessionStorage.setItem(KEY, token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "refresh_token" } }],
    },
    {
      code: "localStorage.apiKey = key;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "apiKey" } }],
    },
    {
      code: "localStorage['jwt'] = value;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "jwt" } }],
    },
    {
      code: "document.cookie = `session_token=${token}; path=/`;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "session_token" } }],
    },
    {
      code: "window.document.cookie = 'password=' + value;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "password" } }],
    },
    {
      name: "token-in-local-storage",
      filename: "src/session.ts",
      code: "export function remember(token: string): void {\n  localStorage.setItem(\"accessToken\", token);\n}\n",
      errors: [{ messageId: "noCredentialInBrowserStorage" }],
    },
    {
      name: "computed setItem and storage receiver",
      code: "window['localStorage']['setItem']('authToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "authToken" } }],
    },
    {
      name: "computed document and cookie property",
      code: "window['document']['cookie'] = 'session_token=' + token;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "session_token" } }],
    },
    {
      name: "template literal cookie name from const binding",
      code: "const COOKIE_KEY = 'access_token'; document.cookie = `${COOKIE_KEY}=${token}; path=/`;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "access_token" } }],
    },
    {
      name: "single-hop const cookie assignment",
      code: "const COOKIE_VAL = 'refresh_token=' + token; document.cookie = COOKIE_VAL;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "refresh_token" } }],
    },
    {
      name: "multi-hop const cookie assignment",
      code: "const RAW = 'refresh_token=' + token; const COOKIE_VAL = RAW; document.cookie = COOKIE_VAL;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "refresh_token" } }],
    },
    {
      name: "ambient browser cookieStore.set two-argument overload",
      code: "await cookieStore.set('access_token', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "access_token" } }],
    },
    {
      name: "ambient browser cookieStore.set object overload",
      code: "await cookieStore.set({ name: 'refresh_token', value: token, path: '/' });",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "refresh_token" } }],
    },
    {
      name: "ambient browser window.cookieStore.set with const options",
      code: "const opts = { name: 'api_key', value: key }; await window.cookieStore.set(opts);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "api_key" } }],
    },
    {
      name: "ambient browser cookieStore.set with optional chaining and spread options",
      code: "const base = { name: 'session_token', value: token }; await globalThis.window?.cookieStore?.set({ ...base, path: '/' });",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "session_token" } }],
    },
    {
      name: "local const alias of localStorage",
      code: "const store = localStorage; store.setItem('accessToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "accessToken" } }],
    },
    {
      name: "local const alias of sessionStorage with property write",
      code: "const store = window.sessionStorage; store.apiKey = key;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "apiKey" } }],
    },
    {
      name: "destructured localStorage alias from globalThis",
      code: "const { localStorage: ls } = globalThis; ls.setItem('jwt', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "jwt" } }],
    },
    {
      name: "destructured cookieStore alias from window",
      code: "const { cookieStore: cs } = window; await cs.set('authToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "authToken" } }],
    },
    {
      name: "conditional storage selection",
      code: "const store = persist ? localStorage : sessionStorage; store.setItem('accessToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "accessToken" } }],
    },
    {
      name: "chained globalThis.window.localStorage and optional chaining",
      code: "globalThis.window?.localStorage?.setItem('authToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "authToken" } }],
    },
    {
      name: "local document alias",
      code: "const doc = globalThis.window.document; doc.cookie = 'access_token=' + token;",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "access_token" } }],
    },
    {
      name: "Reflect.set into localStorage",
      code: "Reflect.set(localStorage, 'accessToken', token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "accessToken" } }],
    },
    {
      name: "Reflect.set into document.cookie",
      code: "Reflect.set(document, 'cookie', 'session_token=' + token);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "session_token" } }],
    },
    {
      name: "Object.assign into sessionStorage",
      code: "Object.assign(sessionStorage, { accessToken: token, theme: 'dark' });",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "accessToken" } }],
    },
    {
      name: "Object.assign reports at call site for const payload",
      code: "const payload = { accessToken: token };\nObject.assign(localStorage, payload);",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "accessToken" }, line: 2 }],
    },
    {
      name: "Object.assign with spread source into localStorage",
      code: "const base = { accessToken: token }; Object.assign(localStorage, { ...base });",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "accessToken" } }],
    },
    {
      name: "Object.assign into document.cookie",
      code: "Object.assign(document, { cookie: 'access_token=' + token });",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "access_token" } }],
    },
    {
      name: "nested unknown spread invalidates prior cookieStore empty value and expiry",
      code: "const cleared = { name: 'access_token', value: '', expires: 0 }; const overrides = { ...dynamicPayload }; await cookieStore.set({ ...cleared, ...overrides });",
      errors: [{ messageId: "noCredentialInBrowserStorage", data: { key: "access_token" } }],
    },
  ],
});
