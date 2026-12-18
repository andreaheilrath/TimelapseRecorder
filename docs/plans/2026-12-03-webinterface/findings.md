# Web interface: findings

Probes ran on 2026-12-03 on the Mac in the lead's scratchpad
(`probe-web/`). Versions are what PyPI and npm served that day.

## What holds

- **FastAPI 0.165.1 has SSE built in** (`fastapi.sse.EventSourceResponse`,
  `ServerSentEvent`). A path operation with
  `response_class=EventSourceResponse` that yields Pydantic models sends
  each as `data: <json>`. Probed with a discriminated union of two event
  models: wire format correct, `content-type: text/event-stream`. No
  `sse-starlette` needed.
- FastAPI writes the SSE item schema into OpenAPI 3.1
  (`itemSchema` with `contentSchema`). The models it references land in
  `components/schemas`.
- **pydantic-core 2.50.5 ships aarch64 manylinux wheels for cp312 and
  cp313**, so the Pi installs FastAPI from wheels. uvicorn is pure Python
  without the `[standard]` extra (no uvloop/httptools build).
- **Frontend stack builds as planned**: `npm create vite` (Vite 8.4,
  React 19.3, TypeScript 7.0, oxlint as the template's linter),
  Tailwind 4.3 via `@tailwindcss/vite`, shadcn 4.24 (`radix` base),
  lucide-react, RTK 2.16, react-router 8. `npm run build` with TS 7 in
  2 s; a page with Card, Badge, Button and an icon is 84 kB JS gzip.
  Fonts are bundled as files, no CDN at runtime.
- **RTK Query codegen 2.2.0 works next to TypeScript 7**: it brings its own
  TypeScript 5.9 through oazapfts.

## Pitfalls

- `shadcn init` asks for a preset interactively and hangs an agent. Use
  `npx shadcn@latest init -t vite -b radix -p nova -y </dev/null`; `add`
  likewise with `-y </dev/null`. It needs the `@/*` path alias in
  `tsconfig.json` and `tsconfig.app.json` and in `vite.config.ts` first.
- The codegen loads a `.ts` config only with esbuild-runner or ts-node.
  Use a CommonJS config file (`openapi-config.cjs`) instead of a new
  dependency.
- **The codegen does not understand the SSE item schema**: the events
  endpoint comes out as `unknown`, and models referenced only by it get no
  TypeScript type. Hence decision 7 in the plan: event payloads reuse the
  REST response models, so their types come from the REST endpoints.
- **FastAPI 0.165 has native OpenTelemetry** (`telemetry=` on `FastAPI()`).
  Export happens only with `FASTAPI_OTEL_AUTO_CONFIGURE=true` and the
  `opentelemetry` extra, which we do not install. Still pass
  `telemetry={"tracing": False, "metrics": False, "logs": False}` so
  nothing records spans on the Pi.
- `fastapi.testclient` warns that `httpx` is deprecated for Starlette's
  test client and asks for `httpx2` (2.17.1 on PyPI). Dev dependency.
- `scene.toml` is read-modify-written by the recorder (`start_wall`) under
  `<data_dir>/.meta.lock`. Every web write to `scene.toml` must take the
  same lock and re-read inside it, or the two lose each other's changes.
- The recorder's `run()` sleeps up to `IDLE_RECHECK_S` (5 s) between ticks
  and keeps the camera closed while no scene is live. A preview at about
  1 frame/s needs a shorter wait while a preview is requested, and must
  open the camera without a live scene (set-up happens before the first
  scene starts).
- The director already handles a scene that leaves the catalog: it shows
  the preview of the scene now at the same position (`director._sync`).
  Hiding the scene on screen (S11) therefore needs no director change.
- npm 11 asks to approve install scripts (`fsevents`); the build works
  without them.

## Not checked

- uvicorn and FastAPI on the real Pi (CPU and RAM while the player runs).
  Goes into the Pi checklist.
- `vcgencmd get_throttled` and `/sys/class/thermal/thermal_zone0/temp`
  exist on Pi OS Trixie; read through an injected probe, faked in tests.
- polkit rule for power-off and reboot by the service user: written in
  step 5.8, proven only on the Pi.
- Safari on iOS and Chrome on Android against `EventSource` reconnects
  after the phone sleeps: the client also refetches on focus and
  reconnect, so a lost stream heals.

## Sources

- FastAPI source of 0.165.1, `fastapi/sse.py`, `fastapi/applications.py`
  (telemetry defaults), read in the probe venv.
- PyPI JSON API for fastapi, uvicorn, pydantic, pydantic-core (wheel
  list), httpx2; npm registry for the frontend packages.
- shadcn CLI `init --help` 4.24.0; RTK Query codegen run in the probe.
