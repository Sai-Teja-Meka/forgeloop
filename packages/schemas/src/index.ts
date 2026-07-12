import createClient from "openapi-fetch";

import type { paths } from "./schema";

export type * from "./schema";

/**
 * Typed Forgeloop API client — the only sanctioned way to call the API from
 * TypeScript. Regenerate after API changes with `make schema-gen`.
 */
export function createApiClient(baseUrl: string) {
  return createClient<paths>({ baseUrl });
}
