// vitest: shared-module-graph
import rule from "../../src/rules/prefer-server-actions.js";
import { RuleTester } from "./_tester.js";

const RULE_TESTER = new RuleTester({ eslintCompat: true, cwd: process.cwd() });
const NEXT_CLIENT_MODULE = "/repo/app/ui/actions.tsx";
const USE_CLIENT = '"use client"; ';
const GATEWAY_BASE_PATH = [{ basePath: "/gateway" }] as const;

RULE_TESTER.run("prefer-server-actions", rule, {
  valid: [
    {name: "external Axios instance is not same-origin", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; const partner=axios.create({baseURL:'https://partner.example'}); partner.post('/api/orders',data);`},
    {name: "per-call Axios baseURL overrides origin", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; axios.post('/api/orders',data,{baseURL:'https://partner.example'});`},
    {name: "direct Axios config can target external baseURL", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; axios({url:'/api/orders',method:'POST',baseURL:'https://partner.example'});`},
    {name: "unknown Axios request options do not prove origin", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; axios.delete('/api/orders',options);`},
    {name: "mutated Axios member loses transport proof", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; axios.delete=removeCache; axios.delete('/api/items');`},
    {name: "escaped Axios instance loses transport proof", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; const api=axios.create(); configure(api); api.delete('/api/items');`},
    {name: "member receiver writes lose transport proof", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; let api=axios.create(); api=cache; api.delete('/api/items');`},
    { filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}api.post('/api/orders', order);` },
    { filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}axios.put('/api/orders/1');` },
    { filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}request({method:'DELETE',url:'/api/orders/1'});` },
    { filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import {axios} from './custom'; axios.delete('/api/orders');` },
    { filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}import axios from 'axios'; function act(axios){axios.delete('/api/orders');}` },
    {name: "Map keys are not HTTP mutations", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}const cache=new Map(); cache.delete('/api/items');`},
    {name: "reassigned URL does not retain initializer provenance", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}let url='/api/items'; url='https://other.example/items'; fetch(url,{method:'POST'});`},
    {name: "reassigned method does not retain initializer provenance", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}let method='POST'; method='GET'; fetch('/api/items',{method});`},
    {name: "mutated config does not retain initializer provenance", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}const init={method:'POST'}; init.method='GET'; fetch('/api/items',init);`},
    {name: "later method property determines request", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}fetch('/api/items',{method:'POST',method:'GET'});`},
    {name: "spread configuration may override mutation", filename: NEXT_CLIENT_MODULE, code: `${USE_CLIENT}fetch('/api/items',{method:'POST',...options});`},
    { name: "public no-match example", filename: "app/tasks/page.tsx", code: "import { createTask } from './actions'; await createTask(input);" },
    {
      name: "ignores Angular modules because they cannot use Server Actions",
      code: [
        'import { inject } from "@angular/core";',
        'import { HttpClient } from "@angular/common/http";',
        'const http = inject(HttpClient);',
        'export const addTask = (task) => http.post("/api/tasks", task);',
      ].join("\n"),
      filename: "/repo/src/app/services/tasks.service.ts",
    },
    {
      name: "ignores Vue modules because they cannot use Server Actions",
      code: 'import { ref } from "vue"; api.post("/api/tasks");',
    },
    {
      name: "ignores Svelte modules because they cannot use Server Actions",
      code: 'import { onMount } from "svelte"; api.post("/api/tasks");',
    },
    {
      name: "ignores Solid modules because they cannot use Server Actions",
      code: 'import { createSignal } from "solid-js"; api.post("/api/tasks");',
    },
    {
      name: "ignores Nest modules because they cannot use Server Actions",
      code: 'import { Injectable } from "@nestjs/common"; api.post("/api/tasks");',
    },
    {
      name: "ignores Ember modules because they cannot use Server Actions",
      code: 'import Service from "@ember/service"; api.post("/api/tasks");',
    },
    {
      name: "ignores RxJS modules because they cannot use Server Actions",
      code: 'import { of } from "rxjs"; api.post("/api/tasks");',
    },
    {
      name: "ignores non-React modules regardless of import position",
      code: 'api.post("/api/tasks"); import { ref } from "vue";',
    },
    {
      name: "ignores React Vite modules without positive Next.js evidence",
      code: 'import React from "react"; api.post("/api/tasks");',
      filename: "/repo/src/components/actions.tsx",
    },
    {
      name: "ignores Vite pages paths without a use-client directive",
      code: 'import React from "react"; api.post("/api/tasks");',
      filename: "/repo/src/pages/actions.tsx",
    },
    {
      name: "still allows GET requests in a Next.js module",
      code: `${USE_CLIENT}fetch('/api/users');`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "still allows external mutations in a Next.js module",
      code: `${USE_CLIENT}fetch('https://api.example.com/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "does not infer an unconfigured base path",
      code: `${USE_CLIENT}fetch('/gateway/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "does not infer a client boundary from a Next import",
      code: 'import { useRouter } from "next/navigation"; fetch("/api/items", { method: "POST" });',
      filename: "/repo/src/components/actions.tsx",
    },
    {
      name: "does not treat a misplaced string as a client directive",
      code: `work(); "use client"; fetch('/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "ignores a locally shadowed fetch wrapper",
      code: `${USE_CLIENT}const fetch = clientFetch; fetch('/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "ignores a locally shadowed window receiver",
      code: `${USE_CLIENT}function act(window) { window.fetch('/api/users', { method: 'POST' }); }`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "requires an exact configured base path segment",
      code: `${USE_CLIENT}fetch('/gateway-v2/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      options: GATEWAY_BASE_PATH,
    },
    {
      name: "does not reinterpret absolute URLs under a configured base path",
      code: `${USE_CLIENT}fetch('https://example.com/gateway/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      options: GATEWAY_BASE_PATH,
    },
    {
      name: "ignores codemod fixtures because they are not running code",
      code: "fetch('/api/todos', { method: 'POST' });",
      filename: "/repo/src/v5/__testfixtures__/bug-reports.input.tsx",
    },
    {
      name: "ignores test files",
      code: "fetch('/api/todos', { method: 'POST' });",
      filename: "/repo/src/todos.test.ts",
    },
    {
      name: "ignores scripts",
      code: "fetch('/api/todos', { method: 'POST' });",
      filename: "/repo/scripts/seed.ts",
    },
    {
      name: "ignores App Router route handlers",
      code: `${USE_CLIENT}fetch('/api/todos', { method: 'POST' });`,
      filename: "/repo/app/(admin)/api/todos/route.ts",
    },
    {
      name: "ignores middleware modules",
      code: `${USE_CLIENT}fetch('/api/todos', { method: 'POST' });`,
      filename: "/repo/src/middleware.ts",
    },
    {
      name: "ignores use-server modules",
      code: `'use server'; ${USE_CLIENT}fetch('/api/todos', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "ignores server-only modules",
      code: `${USE_CLIENT}import 'server-only'; fetch('/api/todos', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "ignores next-server modules",
      code: `${USE_CLIENT}import { NextResponse } from 'next/server'; fetch('/api/todos', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
    },
    {
      name: "ignores Pages Router API handlers",
      code: "fetch('/api/todos', { method: 'POST' });",
      filename: "/repo/pages/api/todos.ts",
    },

    { code: "fetch('/api/users');" },
    { code: "fetch('/api/users', { method: 'GET' });" },

    { code: "fetch('https://api.example.com/users', { method: 'POST' });" },

    { code: "fetch('/other/users', { method: 'POST' });" },

    { code: "api.get('/api/users');" },
    {
      name: "ignores Express route definitions with inline arrow handlers",
      code: "router.post('/api/users', (req, res) => res.json({}));",
    },
    {
      name: "ignores Express route definitions with inline function handlers",
      code: "router.delete('/api/users/:id', function (req, res) {});",
    },
    {
      name: "ignores Express route definitions with variable handlers",
      code: [
        "const handler = (req, res) => res.json({});",
        "router.post('/api/users', handler);",
      ].join("\n"),
    },
    {
      name: "ignores Express route definitions with declared handlers",
      code: [
        "function handler(req, res) { res.json({}); }",
        "router.post('/api/users', handler);",
      ].join("\n"),
    },

    { code: "axios({ method: 'get', url: '/api/users' });" },

    {
      code: "axios({ method: 'post', url: 'https://x.com/api/users' });",
    },

    {
      code: "const method = 'GET'; fetch('/api/users', { method });",
    },
  ],
  invalid: [
    { name: "public match example", filename: "app/tasks/page.tsx", code: "'use client'; await fetch('/api/tasks', { method: 'POST', body });", errors: [{ messageId: "preferServerAction" }] },

    {
      code: `${USE_CLIENT}const r = await fetch('/api/data', { method: 'POST', body });`,
      filename: "/repo/src/pages/index.tsx",
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      code: `${USE_CLIENT}fetch('/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports a mutation against the exact API root",
      code: `${USE_CLIENT}fetch('/api', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      code: `${USE_CLIENT}fetch('/api/users/1', { method: 'DELETE' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {

      code: `${USE_CLIENT}fetch('/api/users/1', { method: 'put' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      code: `${USE_CLIENT}fetch(\`/api/literal\`, { method: 'PATCH' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {

      code: `${USE_CLIENT}fetch(\`/api/\${id}\`, { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },

    {
      code: `${USE_CLIENT}import api from 'axios'; api.post('/api/orders', { total: 1 });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "flags member mutations whose payload is an identifier",
      code: `${USE_CLIENT}import axios from 'axios'; const api=axios.create(); api.post('/api/orders', order);`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      code: `${USE_CLIENT}import axios from 'axios'; axios.put('/api/orders/1');`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },

    {
      code: `${USE_CLIENT}import axios from 'axios'; axios({ method: 'post', url: '/api/orders' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {

      code: `${USE_CLIENT}import request from 'axios'; request({ method: 'DELETE', url: '/api/orders/1' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },

    {
      code: `${USE_CLIENT}const url = '/api/orders'; fetch(url, { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      code: `${USE_CLIENT}import axios from 'axios'; const cfg = { method: 'post', url: '/api/orders' }; axios(cfg);`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports fetch mutations under a configured Next base path",
      code: `${USE_CLIENT}fetch('/gateway/api/users', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      options: GATEWAY_BASE_PATH,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports the exact API root under a configured Next base path",
      code: `${USE_CLIENT}fetch('/gateway/api', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      options: GATEWAY_BASE_PATH,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports dynamic templates under a configured Next base path",
      code: `${USE_CLIENT}import api from 'axios'; api.delete(\`/gateway/api/users/\${id}\`);`,
      filename: NEXT_CLIENT_MODULE,
      options: GATEWAY_BASE_PATH,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports nested configured base paths",
      code: `${USE_CLIENT}import axios from 'axios'; axios({ method: 'patch', url: '/global/show/api/tickets/1' });`,
      filename: NEXT_CLIENT_MODULE,
      options: [{ basePath: "/global/show" }],
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports window.fetch internal API mutations",
      code: `${USE_CLIENT}window.fetch('/api/orders', { method: 'POST' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports globalThis.fetch internal API mutations",
      code: `${USE_CLIENT}globalThis.fetch('/api/orders', { method: 'PATCH' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }],
    },
    {
      name: "reports self.fetch and computed window['fetch'] internal API mutations",
      code: `${USE_CLIENT}self.fetch('/api/orders', { method: 'DELETE' }); window['fetch']('/api/orders', { method: 'PUT' });`,
      filename: NEXT_CLIENT_MODULE,
      errors: [{ messageId: "preferServerAction" }, { messageId: "preferServerAction" }],
    },
  ],
});
