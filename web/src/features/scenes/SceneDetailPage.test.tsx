import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter, Route, Routes } from "react-router";
import { Toaster } from "sonner";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import { api, type SceneSummary } from "@/shared/api/generated";
import { makeScene } from "@/test/scenes";
import { fakeServer, json } from "@/test/server";
import { SceneDetailPage } from "./SceneDetailPage";

/**
 * The page of the scene `garten`; returns the changes it sends and a way
 * to show it as another phone changed it.
 */
function renderPage(scene: Partial<SceneSummary> = {}) {
  const store = makeStore();
  const requests = fakeServer((request) =>
    request.method === "GET"
      ? json([makeScene(scene)])
      : new Response(null, { status: 204 }),
  );
  render(
    <Provider store={store}>
      <MemoryRouter initialEntries={["/szenen/garten"]}>
        <Routes>
          <Route path="/szenen/:id" element={<SceneDetailPage />} />
          <Route path="/recorder" element={<p>Recorder</p>} />
        </Routes>
      </MemoryRouter>
      <Toaster />
    </Provider>,
  );
  const changes = () => requests.filter(({ method }) => method !== "GET");
  // As the event stream writes it; the page sees it a frame later.
  const changedElsewhere = (change: Partial<SceneSummary>) =>
    store.dispatch(
      api.util.upsertQueryEntries([
        {
          endpointName: "listScenes",
          arg: undefined,
          value: [makeScene({ ...scene, ...change })],
        },
      ]),
    );
  return { user: userEvent.setup(), changes, changedElsewhere };
}

describe("scene page", () => {
  it.each([
    [false, true],
    [true, false],
  ])("S11: hidden %s shows the switch on: %s", async (hidden, on) => {
    renderPage({ hidden });

    const toggle = await screen.findByRole("switch", {
      name: /In der Wiedergabe zeigen/,
    });

    expect(toggle.getAttribute("aria-checked")).toBe(String(on));
  });

  it("saves the tempo and says how long the scene then runs", async () => {
    const { user, changes } = renderPage({ frame_count: 5400 });
    const choice = (name: string) => screen.getByRole("button", { name });
    await screen.findByLabelText("Titel");
    expect(choice("Standard").getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText(/läuft damit etwa 60 Sekunden/)).toBeTruthy();

    await user.click(choice("6×"));
    expect(screen.getByText(/läuft damit etwa 30 Sekunden/)).toBeTruthy();
    await user.click(choice("Speichern"));

    await waitFor(() => expect(changes()).toHaveLength(1));
    expect(await changes()[0].json()).toEqual({ tempo: 6 });
  });

  it("goes back to the default tempo", async () => {
    const { user, changes } = renderPage({ tempo: 6 });
    await screen.findByLabelText("Titel");

    await user.click(screen.getByRole("button", { name: "Standard" }));
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(changes()).toHaveLength(1));
    expect(await changes()[0].json()).toEqual({ tempo: null });
  });

  it("saves title, description and the switch", async () => {
    const { user, changes } = renderPage({ hidden: true });

    const title = await screen.findByLabelText("Titel");
    await user.clear(title);
    await user.type(title, "Neuer Garten");
    await user.type(screen.getByLabelText("Beschreibung"), "Im Herbst");
    await user.click(screen.getByText("In der Wiedergabe zeigen"));
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(changes()).toHaveLength(1));
    const [request] = changes();
    expect([request.method, new URL(request.url).pathname]).toEqual([
      "PATCH",
      "/api/scenes/garten",
    ]);
    expect(await request.json()).toEqual({
      title: "Neuer Garten",
      description: "Im Herbst",
      hidden: false,
    });
  });

  it("sends only the fields edited, so other phones' changes stay", async () => {
    const { user, changes } = renderPage({ hidden: true });

    await user.type(await screen.findByLabelText("Beschreibung"), "Im Herbst");
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(changes()).toHaveLength(1));
    expect(await changes()[0].json()).toEqual({ description: "Im Herbst" });
  });

  it("sends nothing when nothing was edited", async () => {
    const { user, changes } = renderPage();

    await screen.findByLabelText("Titel");
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    expect(await screen.findByText("Nichts geändert.")).not.toBeNull();
    expect(changes()).toHaveLength(0);
  });

  it("moves a switch not touched here when another phone hides the scene", async () => {
    const { changedElsewhere } = renderPage({ hidden: false });
    const toggle = await screen.findByRole("switch", {
      name: /In der Wiedergabe zeigen/,
    });

    changedElsewhere({ hidden: true });

    await waitFor(() =>
      expect(toggle.getAttribute("aria-checked")).toBe("false"),
    );
  });

  it("keeps a description typed here while the title follows another phone", async () => {
    const { user, changedElsewhere } = renderPage({ description: null });
    await user.type(await screen.findByLabelText("Beschreibung"), "Im Herbst");

    changedElsewhere({ title: "Anderer Garten", description: "Von B" });

    await waitFor(() =>
      expect(screen.getByLabelText<HTMLInputElement>("Titel").value).toBe(
        "Anderer Garten",
      ),
    );
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Beschreibung").value,
    ).toBe("Im Herbst");
  });

  it("has no interval: only the live scene records", async () => {
    renderPage();

    await screen.findByLabelText("Titel");
    expect(screen.queryByRole("group", { name: "Intervall" })).toBeNull();
  });

  it("leads to the Recorder tab for the live scene", async () => {
    renderPage({ live: true });

    expect(await screen.findByText("Recorder")).not.toBeNull();
    expect(screen.queryByLabelText("Titel")).toBeNull();
  });

  it("shows the slug", async () => {
    renderPage();

    expect(await screen.findByText("garten")).not.toBeNull();
  });

  it("says so for a scene that is not in the list", async () => {
    fakeServer(() => json([]));
    render(
      <Provider store={makeStore()}>
        <MemoryRouter initialEntries={["/szenen/fehlt"]}>
          <Routes>
            <Route path="/szenen/:id" element={<SceneDetailPage />} />
          </Routes>
        </MemoryRouter>
      </Provider>,
    );

    expect(
      await screen.findByText("Diese Szene gibt es nicht."),
    ).not.toBeNull();
  });
});
