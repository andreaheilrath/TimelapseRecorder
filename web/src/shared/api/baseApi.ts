import { createApi, fetchBaseQuery } from "@reduxjs/toolkit/query/react";

// Endpoints come only from codegen (generated.ts), which injects them here.
export const baseApi = createApi({
  baseQuery: fetchBaseQuery({
    baseUrl: "/",
    // The service refuses a changing request without it: another site's
    // page cannot set it without a CORS preflight, which is never allowed.
    prepareHeaders: (headers) => {
      headers.set("X-Zeitmaschine", "1");
      return headers;
    },
  }),
  refetchOnFocus: true,
  refetchOnReconnect: true,
  endpoints: () => ({}),
});
