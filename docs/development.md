# Development on the Mac

```bash
./tool.sh init                                 # dependencies, pre-commit
./tool.sh test                                 # tests
./tool.sh lint                                 # black, isort, pylint, frontend; checks that the built files are current
./tool.sh run scene new "Test" --interval 2    # live scene, one picture every 2 s
./tool.sh run record                           # window 1: recorder
./tool.sh run play --windowed                  # window 2: player
```

The player runs in a 540×960 window; the keys are a, s, d, q, e, as on the
Pi. To simulate a power cut, kill the recorder hard in the middle of a run
(`kill -9`) and start it again: the scene keeps loading and the gap is
marked. On the first start, macOS asks once for camera permission for the
terminal app.

A folder of JPEG frames from elsewhere becomes a scene that is not live
like this:

```bash
./tool.sh run scene import-frames ~/Pictures/BuildingSite --title "Building site" --interval 30
```

The pictures are sorted by file name and hard-linked (copied if on another
drive); the source stays unchanged. A second run with the same title only
adds pictures that are new.

## Web interface

The frontend is in `web/` (React, Vite). Once beforehand, needs Node and
internet:

```bash
./tool.sh web-init                             # npm packages into web/node_modules
```

Start backend and frontend separately, each in its own terminal:

```bash
./tool.sh run web --port 8000                  # backend on http://localhost:8000/
./tool.sh web-dev                              # frontend with live reload on http://localhost:5173/
```

`./tool.sh run web` reads the same data folder as recorder and player
(`~/zeitmaschine-data`); use `--data-dir <folder>` for another one.
Without `--port` it uses port 80 as on the Pi; `web-dev` forwards `/api`
to port 8000, though (`web/vite.config.ts`). If 5173 is taken, Vite picks
the next free port and says so. „Neu starten“ and „Herunterfahren“ do
nothing on the Mac.

The backend alone serves the last built frontend from
`src/zeitmaschine/web/static/`. After a change to the frontend or the API:

```bash
./tool.sh web-build                            # rebuilds openapi.json, API client and static/
```

The Pi has no Node: `web/openapi.json`, the generated API client
(`web/src/shared/api/generated.ts`) and `static/` are checked in and reach
the Pi with `./zm update`. `./tool.sh lint` fails if one of them does not
match the code; then run `./tool.sh web-build` and commit the result too.
Frontend tests: `npm --prefix web test`.

To try it on the phone against the Mac: Mac and phone on the same Wi-Fi,
backend on all addresses (that is already the default, spelled out here):

```bash
./tool.sh run web --port 8000 --host 0.0.0.0
ipconfig getifaddr en0                         # the Mac's address on the Wi-Fi
```

and open `http://<Mac address>:8000/` on the phone. This shows the built
frontend, so run `./tool.sh web-build` first. The first time, macOS may
ask whether Python may accept incoming connections.
