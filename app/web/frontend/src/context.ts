import { createContext, useContext } from "react";
import type { BuildSummary, LlmEntry, ViewerMode } from "./api";

export type ViewerTarget = { modelUrl: string; title: string; parts?: number | null; mode?: ViewerMode; version?: number };

export type AppState = {
  builds: BuildSummary[];
  buildsLoaded: boolean;
  refreshBuilds: () => void;
  llms: LlmEntry[];
  /** The model that reads quick changes the rules do not understand. */
  quickModel: LlmEntry | null;
  refreshLlms: () => void;
  openViewer: (target: ViewerTarget) => void;
};

export const AppContext = createContext<AppState | null>(null);

export function useApp(): AppState {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp outside <AppContext.Provider>");
  return ctx;
}
