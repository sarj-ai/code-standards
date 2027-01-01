import type { Shown } from "./file";
import { type Hidden } from "./file";

export type { Closed } from "./file";
export type View = "agent" | "claims" | "overview";
export type Both = Hidden | Shown | View;
