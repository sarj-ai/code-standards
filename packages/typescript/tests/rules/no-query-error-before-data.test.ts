import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-query-error-before-data.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/call-notes.tsx";
const errors = [{ messageId: "noQueryErrorBeforeData" }];
const QUERY_IMPORT = "import { useMutation, useQuery } from \"@tanstack/react-query\";";
const inNotes = (body: string, imports = QUERY_IMPORT): string => `${imports}
export function CallNotes({ options, shown }) {
  ${body}
}`;
const LOADED = "if (notes.data === undefined) return <p>Loading</p>; return <ul>{notes.data.map((note) => <li key={note}>{note}</li>)}</ul>;";

ruleTester().run("no-query-error-before-data", rule, {
  valid: [
    { name: "an exit on isLoadingError", filename, code: inNotes(`const notes = useQuery(options); if (notes.isLoadingError) return <p>Failed</p>; ${LOADED}`) },
    { name: "an error that needs missing data", filename, code: inNotes(`const notes = useQuery(options); if (notes.isError && notes.data === undefined) return <p>Failed</p>; ${LOADED}`) },
    { name: "data shown before the error", filename, code: inNotes("const notes = useQuery(options); if (notes.data) return <ul>{notes.data.length}</ul>; if (notes.isError) return <p>Failed</p>; return <p>Loading</p>;") },
    { name: "an error inside the missing-data branch", filename, code: inNotes("const notes = useQuery(options); if (notes.data === undefined) { if (notes.isError) return <p>Failed</p>; return <p>Loading</p>; } return <ul>{notes.data.length}</ul>;") },
    { name: "an error view that never reads data", filename, code: inNotes("const notes = useQuery(options); if (notes.isError) return <p>Failed</p>; return <p>{shown}</p>;") },
    { name: "an error branch that does not exit", filename, code: inNotes(`const notes = useQuery(options); if (notes.isError) console.error(notes.error); ${LOADED}`) },
    { name: "a mutation result", filename, code: inNotes("const save = useMutation(options); if (save.isError) return <p>Failed</p>; return <p>{save.data?.id}</p>;") },
    { name: "a destructured mutation result", filename, code: inNotes("const { data, isError } = useMutation(options); if (isError) return <p>Failed</p>; return <p>{data?.id}</p>;") },
    { name: "data of another result", filename, code: inNotes("const notes = useQuery(options); const calls = useQuery(shown); if (notes.isError) return <p>Failed</p>; return <p>{calls.data?.length}</p>;") },
    { name: "a local flag named isError", filename, code: inNotes("const { data } = useQuery(options); const isError = shown === \"failed\"; if (isError) return <p>Failed</p>; return <p>{data?.length}</p>;") },
    { name: "an isError destructured without data", filename, code: inNotes("const { isError } = useQuery(options); const data = shown; if (isError) return <p>Failed</p>; return <p>{data}</p>;") },
    { name: "a result whose every fetch is a new load", filename, code: inNotes("const { data, isError, isFetching } = useQuery(options); if (isFetching) return <p>Checking</p>; if (isError) return <p>Failed</p>; return <p>{data?.length}</p>;") },
    { name: "a result object whose every fetch is a new load", filename, code: inNotes(`const notes = useQuery(options); if (notes.isFetching) return <p>Checking</p>; if (notes.isError) return <p>Failed</p>; ${LOADED}`) },
    { name: "an exit on fetching after the error", filename, code: inNotes("const { data, isError, isFetching } = useQuery(options); if (isError) return <p>Failed</p>; if (data === undefined || isFetching) return <p>Loading</p>; return <p>{data.length}</p>;") },
    { name: "both error states named", filename, code: inNotes(`const notes = useQuery(options); if (notes.isLoadingError || notes.isRefetchError) return <p>Failed</p>; ${LOADED}`) },
    { name: "a file without TanStack Query", filename, code: inNotes(`const notes = shown; if (notes.isError) return <p>Failed</p>; ${LOADED}`, "") },
    { name: "an awaited response", filename, code: `${QUERY_IMPORT}\nexport async function load(api) { const response = await api.load(); if (response.isError) throw new Error("failed"); return response.data; }` },
    { name: "plain props", filename, code: `${QUERY_IMPORT}\nexport function Notes({ data, isError }) { if (isError) return <p>Failed</p>; return <p>{data.length}</p>; }` },
    { name: "a mutation result as a parameter", filename, code: `import type { UseMutationResult } from "@tanstack/react-query";\nexport function Saved({ save }: { save: UseMutationResult<string> }) { if (save.isError) return <p>Failed</p>; return <p>{save.data}</p>; }` },
    { name: "a mutation beside a query in one parameter", filename, code: `import type { UseMutationResult, UseQueryResult } from "@tanstack/react-query";\nexport function Saved({ notes, save }: { notes: UseQueryResult<string>; save: UseMutationResult<string> }) { if (save.isError) return <p>Failed</p>; return <p>{notes.data}{save.data}</p>; }` },
    { name: "combined suspense queries", filename, code: inNotes("const { data, isError } = useSuspenseQueries(options); if (isError) return <p>Failed</p>; return <p>{data.length}</p>;") },
    { name: "combined queries", filename, code: inNotes("const { data, isError } = useQueries(options); if (isError) return <p>Failed</p>; return <p>{data.length}</p>;") },
    { name: "a test file", filename: "src/components/call-notes.test.tsx", code: inNotes(`const notes = useQuery(options); if (notes.isError) return <p>Failed</p>; ${LOADED}`) },
  ],
  invalid: [
    { name: "an exit on isError before data", filename, code: inNotes(`const notes = useQuery(options); if (notes.isError) return <p>Failed</p>; ${LOADED}`), errors: [{ messageId: "noQueryErrorBeforeData", line: 3, column: 40 }] },
    { name: "a block that exits", filename, code: inNotes(`const notes = useQuery(options); if (notes.isError) { return <p>Failed</p>; } ${LOADED}`), errors },
    { name: "a destructured result", filename, code: inNotes("const { data, isError } = useQuery(options); if (isError) return <p>Failed</p>; if (data === undefined) return <p>Loading</p>; return <ul>{data.length}</ul>;"), errors },
    { name: "a renamed destructured result", filename, code: inNotes("const { data: list = [], isError: failed } = useQuery(options); if (failed) return <p>Failed</p>; return <ul>{list.length}</ul>;"), errors },
    { name: "a result received as a prop", filename, code: `import type { UseQueryResult } from "@tanstack/react-query";\nexport function Loaded({ query }: { query: UseQueryResult<string[]> }) { if (query.isPending) return <p>Loading</p>; if (query.isError) return <p>Failed</p>; return <ul>{query.data.length}</ul>; }`, errors },
    { name: "a custom hook", filename, code: inNotes(`const notes = useNotes(options); if (notes.isError) return <p>Failed</p>; ${LOADED}`), errors },
    { name: "an infinite query", filename, code: inNotes("const { data, isError } = useInfiniteQuery(options); if (isError) return <p>Failed</p>; return <p>{data?.pages.length}</p>;"), errors },
    { name: "a hook that maps the result to a state", filename, code: `${QUERY_IMPORT}\nexport function useNotes(options) { const query = useQuery(options); if (query.isError) return { state: "error" }; return query.data ? { state: "ready", notes: query.data } : { state: "loading" }; }`, errors },
    { name: "another result that is fetching", filename, code: inNotes(`const notes = useQuery(options); const calls = useQuery(shown); if (calls.isFetching) return <p>Checking</p>; if (notes.isError) return <p>Failed</p>; ${LOADED}`), errors },
    { name: "a fetching test that needs more", filename, code: inNotes(`const notes = useQuery(options); if (notes.isFetching && shown) return <p>Checking</p>; if (notes.isError) return <p>Failed</p>; ${LOADED}`), errors },
    { name: "an error thrown to a boundary", filename, code: inNotes(`const notes = useQuery(options); if (notes.isError) throw notes.error; ${LOADED}`), errors },
    { name: "data read in a later callback", filename, code: inNotes("const notes = useQuery(options); if (notes.isError) return <p>Failed</p>; return <button onClick={() => shown(notes.data)}>Copy</button>;"), errors },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-query-error-before-data"])).resolves.toBeGreaterThan(0);
});
