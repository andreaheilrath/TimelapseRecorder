import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { Toaster } from "sonner";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import type { Trash, TrashedSceneSummary } from "@/shared/api/generated";
import { fakeServer, json } from "@/test/server";
import { TrashSection } from "./TrashSection";

function trashed(fields: Partial<TrashedSceneSummary>): TrashedSceneSummary {
  return {
    id: "garten",
    title: "Garten",
    readable: true,
    hidden: false,
    frame_count: 12400,
    size_bytes: 1_200_000_000,
    deleted_at: "2026-12-01T10:00:00Z",
    first_wall: "2026-11-01T08:00:00+01:00",
    thumb_index: 12399,
    ...fields,
  };
}

const TRASH: Trash = {
  scenes: [
    trashed({}),
    trashed({
      id: "test",
      title: "Test",
      hidden: true,
      frame_count: 3,
      size_bytes: 450_000,
    }),
  ],
  size_bytes: 1_200_450_000,
};

/**
 * The trash section over `trash`; the server answers every change with
 * OK and then lists `after`, as it does after `changeOnServer()`, a
 * change made elsewhere. Returns what it sends besides reading.
 */
function renderTrash(
  trash: Trash = TRASH,
  after: Trash = trash,
  emptied: string[] = ["garten", "test"],
) {
  let changed = false;
  const requests = fakeServer((request) => {
    if (request.method === "GET") return json(changed ? after : trash);
    changed = true;
    if (request.url.endsWith("/restore")) return json({ id: "garten" });
    if (new URL(request.url).pathname === "/api/trash")
      return json({ ids: emptied });
    return new Response(null, { status: 204 });
  });
  const store = makeStore();
  const page = (sceneIds: string) => (
    <Provider store={store}>
      <MemoryRouter>
        <TrashSection sceneIds={sceneIds} />
      </MemoryRouter>
      <Toaster />
    </Provider>
  );
  const { rerender } = render(page("a"));
  // The scene list as the event stream brings it.
  const listChanged = (sceneIds: string) => rerender(page(sceneIds));
  const sent = () =>
    requests
      .filter(({ method }) => method !== "GET")
      .map(({ method, url }) => `${method} ${new URL(url).pathname}`);
  const reads = () => requests.filter(({ method }) => method === "GET").length;
  const bodies = () =>
    requests
      .filter(({ method }) => method !== "GET")
      .map((request) => request.clone().json());
  const changeOnServer = () => {
    changed = true;
  };
  return {
    user: userEvent.setup(),
    sent,
    reads,
    bodies,
    listChanged,
    changeOnServer,
  };
}

/** Opens the section; returns it. */
async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: /Papierkorb/ }));
  return screen.getByRole("region", { name: "Papierkorb" });
}

function card(title: string) {
  return screen.getByText(title).closest("li") as HTMLElement;
}

describe("trash", () => {
  it("is not there while empty", async () => {
    const { reads } = renderTrash({ scenes: [], size_bytes: 0 });

    await waitFor(() => expect(reads()).toBe(1));
    expect(screen.queryByText("Papierkorb")).toBeNull();
  });

  it("starts shut, saying how many scenes and how much space", async () => {
    renderTrash();

    const head = await screen.findByRole("button", { name: /Papierkorb/ });
    expect(head.textContent).toContain("2 Szenen · 1,2 GB");
    expect(head.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("Garten")).toBeNull();
  });

  it("lists each scene with frames, size and thumbnail; marks hidden ones", async () => {
    const { user } = renderTrash();

    const section = await open(user);

    expect(within(section).getByText(/belegen weiter Platz/)).not.toBeNull();
    expect(within(card("Garten")).getByText("12.400 Bilder · 1,2 GB"));
    expect(within(card("Test")).getByText("3 Bilder · 450 kB"));
    expect(within(card("Test")).queryByText("ausgeblendet")).not.toBeNull();
    expect(within(card("Garten")).queryByText("ausgeblendet")).toBeNull();
    await waitFor(() =>
      expect(card("Garten").querySelector("img")?.getAttribute("src")).toBe(
        "/api/trash/garten/frames/12399/thumb?w=160",
      ),
    );
  });

  it("restores a scene and shows the trash without it", async () => {
    const { user, sent } = renderTrash(TRASH, {
      scenes: [TRASH.scenes[1]],
      size_bytes: 450_000,
    });
    await open(user);

    await user.click(
      within(card("Garten")).getByRole("button", {
        name: "„Garten“ wiederherstellen",
      }),
    );

    expect(await screen.findByText("„Garten“ ist wieder da.")).not.toBeNull();
    expect(sent()).toEqual(["POST /api/trash/garten/restore"]);
    await waitFor(() =>
      expect(screen.queryByText("12.400 Bilder · 1,2 GB")).toBeNull(),
    );
  });

  it("purges only after a confirmation that says it cannot be undone", async () => {
    const { user, sent } = renderTrash();
    await open(user);

    await user.click(
      within(card("Garten")).getByRole("button", {
        name: "„Garten“ endgültig löschen",
      }),
    );
    const dialog = screen.getByRole("alertdialog");
    expect(
      within(dialog).getByText("„Garten“ endgültig löschen?"),
    ).not.toBeNull();
    expect(dialog.textContent).toContain(
      "Die Szene und ihre 12.400 Bilder werden von der SD-Karte gelöscht. Das gibt 1,2 GB frei und lässt sich nicht rückgängig machen.",
    );
    expect(sent()).toEqual([]);

    await user.click(
      within(dialog).getByRole("button", { name: "Endgültig löschen" }),
    );

    expect(
      await screen.findByText("„Garten“ ist endgültig gelöscht."),
    ).not.toBeNull();
    expect(sent()).toEqual(["DELETE /api/trash/garten"]);
  });

  it("sends nothing when the confirmation is cancelled", async () => {
    const { user, sent } = renderTrash();
    await open(user);

    await user.click(
      within(card("Test")).getByRole("button", {
        name: "„Test“ endgültig löschen",
      }),
    );
    await user.click(screen.getByRole("button", { name: "Abbrechen" }));

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(sent()).toEqual([]);
  });

  it("empties the trash after asking", async () => {
    const { user, sent, bodies } = renderTrash(TRASH, {
      scenes: [],
      size_bytes: 0,
    });
    await open(user);

    await user.click(screen.getByRole("button", { name: "Papierkorb leeren" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toContain(
      "Alle 2 Szenen im Papierkorb werden endgültig von der SD-Karte gelöscht. Das gibt 1,2 GB frei und lässt sich nicht rückgängig machen.",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Endgültig löschen" }),
    );

    expect(
      await screen.findByText("2 Szenen endgültig gelöscht."),
    ).not.toBeNull();
    expect(sent()).toEqual(["DELETE /api/trash"]);
    expect(await bodies()[0]).toEqual({ ids: ["garten", "test"] });
    await waitFor(() => expect(screen.queryByText("Papierkorb")).toBeNull());
  });

  it("empties only the scenes the dialog named, though the list grows", async () => {
    const third = trashed({ id: "neu", title: "Neu", size_bytes: 1_000 });
    const { user, sent, bodies, listChanged, changeOnServer } = renderTrash(
      TRASH,
      {
        scenes: [...TRASH.scenes, third],
        size_bytes: TRASH.size_bytes + 1_000,
      },
    );
    await open(user);
    await user.click(screen.getByRole("button", { name: "Papierkorb leeren" }));
    // Meanwhile another phone deletes a scene.
    changeOnServer();
    listChanged("a/b");
    await waitFor(() => expect(screen.getByText("Neu")).not.toBeNull());

    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toContain("Alle 2 Szenen");
    await user.click(
      within(dialog).getByRole("button", { name: "Endgültig löschen" }),
    );

    await waitFor(() => expect(sent()).toContain("DELETE /api/trash"));
    expect(await bodies().at(-1)).toEqual({ ids: ["garten", "test"] });
  });

  it("says so when another phone emptied the trash first", async () => {
    const { user } = renderTrash(TRASH, TRASH, []);
    await open(user);
    await user.click(screen.getByRole("button", { name: "Papierkorb leeren" }));

    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Endgültig löschen",
      }),
    );

    expect(
      await screen.findByText(
        "Die Szenen waren schon nicht mehr im Papierkorb.",
      ),
    ).not.toBeNull();
  });

  it("offers emptying only for more than one scene", async () => {
    const { user } = renderTrash({
      scenes: [TRASH.scenes[0]],
      size_bytes: TRASH.scenes[0].size_bytes,
    });

    await open(user);

    expect(
      screen.queryByRole("button", { name: "Papierkorb leeren" }),
    ).toBeNull();
  });

  it("offers no restore for a scene it cannot read", async () => {
    const { user } = renderTrash({
      scenes: [trashed({ id: "kaputt", title: "kaputt", readable: false })],
      size_bytes: 1_200_000_000,
    });

    await open(user);

    expect(within(card("kaputt")).getByText("unlesbar · 1,2 GB"));
    expect(
      screen.queryByRole("button", { name: /wiederherstellen/ }),
    ).toBeNull();
    expect(
      screen.getByText("Unlesbar, nicht wiederherstellbar."),
    ).not.toBeNull();
  });

  it("reads the trash again when the scene list changes", async () => {
    const { reads, listChanged } = renderTrash();
    await screen.findByRole("button", { name: /Papierkorb/ });
    listChanged("a");
    expect(reads()).toBe(1);

    listChanged("a/b");

    await waitFor(() => expect(reads()).toBe(2));
  });
});
