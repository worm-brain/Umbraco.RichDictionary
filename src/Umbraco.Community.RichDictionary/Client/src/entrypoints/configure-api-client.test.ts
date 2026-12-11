import { describe, expect, it, vi } from "vitest";
import { createClient } from "../api/client/index.js";
import { configureApiClient, type ApiClientAuthSource } from "./configure-api-client.js";

/** An auth context as 17.0 to 17.2 provide it: no `configureClient`. */
function legacyAuthContext(config: Partial<ReturnType<ApiClientAuthSource["getOpenApiConfiguration"]>> = {}) {
  return {
    getOpenApiConfiguration: () => ({
      base: "https://example.test",
      credentials: "include" as const,
      token: async () => "[redacted]",
      ...config,
    }),
  } satisfies ApiClientAuthSource;
}

describe("configureApiClient", () => {
  it("hands the client to configureClient when the auth context has it", () => {
    const client = createClient();
    const configureClient = vi.fn();
    const getOpenApiConfiguration = vi.fn();
    const authContext = { configureClient, getOpenApiConfiguration } as unknown as ApiClientAuthSource;

    const path = configureApiClient(authContext, client);

    expect({
      path,
      calls: configureClient.mock.calls,
      openApiCalls: getOpenApiConfiguration.mock.calls.length,
    }).toEqual({
      path: "configureClient",
      calls: [[client]],
      openApiCalls: 0,
    });
  });

  it("sets the token, base URL and credentials when the auth context has no configureClient", async () => {
    const client = createClient();

    const path = configureApiClient(legacyAuthContext(), client);

    const config = client.getConfig();
    const token =
      typeof config.auth === "function" ? await config.auth({ scheme: "bearer", type: "http" }) : config.auth;
    expect({ path, token, baseUrl: config.baseUrl, credentials: config.credentials }).toEqual({
      path: "openApiConfiguration",
      token: "[redacted]",
      baseUrl: "https://example.test",
      credentials: "include",
    });
  });

  it("falls back to a same-origin client when the legacy configuration has no base or credentials", () => {
    const client = createClient();

    configureApiClient(legacyAuthContext({ base: undefined, credentials: undefined }), client);

    const config = client.getConfig();
    expect({ baseUrl: config.baseUrl, credentials: config.credentials }).toEqual({
      baseUrl: "",
      credentials: "same-origin",
    });
  });
});
