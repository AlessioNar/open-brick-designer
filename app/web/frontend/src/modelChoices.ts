/** "anthropic/claude-…" -> "anthropic" */
export const providerOf = (model: string) => model.split("/")[0];
