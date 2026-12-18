import { vi } from "vitest";

/**
 * Answers the app's requests with `respond` in place of the network;
 * returns the requests made, in order.
 */
export function fakeServer(
  respond: (request: Request) => Response | Promise<Response>,
) {
  // fetchBaseQuery builds a Request from a path, which Node's Request
  // cannot resolve without a page's address.
  vi.stubGlobal(
    "Request",
    class extends Request {
      constructor(input: RequestInfo | URL, init?: RequestInit) {
        super(
          typeof input === "string" ? new URL(input, location.href) : input,
          init,
        );
      }
    },
  );
  const requests: Request[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    requests.push(request);
    return respond(request);
  });
  return requests;
}

/** A JSON answer. */
export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
