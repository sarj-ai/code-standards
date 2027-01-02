import { WorkerEntrypoint } from "cloudflare:workers";

export type View = "agent" | "claims" | "overview";
export const ref = WorkerEntrypoint;
