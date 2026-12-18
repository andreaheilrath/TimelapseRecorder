// CommonJS, so the codegen reads it without a TypeScript loader.
/** @type {import("@rtk-query/codegen-openapi").ConfigFile} */
module.exports = {
  schemaFile: "./openapi.json",
  apiFile: "./src/shared/api/baseApi.ts",
  apiImport: "baseApi",
  outputFile: "./src/shared/api/generated.ts",
  exportName: "api",
  hooks: true,
  // A server-sent event stream, not a query: events.ts reads it.
  // Thumbnail and camera preview are JPEGs for an <img>, not store data.
  filterEndpoints: (name) =>
    !["events", "getThumb", "getTrashThumb", "getPreviewImage"].includes(name),
};
