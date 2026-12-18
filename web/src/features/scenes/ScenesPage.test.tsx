import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import type { SceneSummary } from "@/shared/api/generated";
import { makeScene } from "@/test/scenes";
import { fakeServer, json } from "@/test/server";
import { makeStatus } from "@/test/status";
import { ScenesPage } from "./ScenesPage";

const SCENES = [
  makeScene({ id: "live", title: "Bühne", live: true }),
  makeScene({ id: "a", title: "A" }),
  makeScene({ id: "b", title: "B", hidden: true }),
  makeScene({ id: "c", title: "C" }),
];

// Moving itself is tested in useMoveScene.test.tsx and format.test.ts:
// jsdom has no layout, which dragging needs.

/**
 * The page over these scenes and a recorder that records; the player
 * turns frames by frameRotation.
 */
function renderPage(scenes: SceneSummary[] = SCENES, frameRotation = 0) {
  fakeServer((request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/trash") return json({ scenes: [], size_bytes: 0 });
    if (path === "/api/status")
      return json(
        makeStatus({ live_scene_id: "live", live_scene_title: "Bühne" }),
      );
    if (path === "/api/player")
      return json({ frame_rotation: frameRotation, rotation: 0 });
    return json(scenes);
  });
  render(
    <Provider store={makeStore()}>
      <MemoryRouter>
        <ScenesPage />
      </MemoryRouter>
    </Provider>,
  );
}

/** Turns the arrows into handles. */
async function startSorting() {
  await userEvent.click(
    await screen.findByRole("button", { name: "Reihenfolge ändern" }),
  );
}

function card(title: string) {
  return screen.getByText(title).closest("li") as HTMLElement;
}

/** The card's thumbnail, once the player's turn is known. */
async function thumbOf(title: string) {
  return waitFor(() => {
    const image = card(title).querySelector("img");
    expect(image).not.toBeNull();
    return image as HTMLImageElement;
  });
}

describe("scenes page", () => {
  it("L1: the recording card holds the live slot above the scenes", async () => {
    renderPage();

    await screen.findByText("Bühne");
    const recording = screen.getByRole("region", { name: "Aufnahme" });
    const list = screen.getByRole("list");
    expect(
      recording.compareDocumentPosition(list) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(recording).queryByText("Bühne")).not.toBeNull();
    // The card stands for the live scene: it has no row of its own.
    expect(within(list).queryByText("Bühne")).toBeNull();
  });

  it("links every scene to its page, with no handle", async () => {
    renderPage();

    await screen.findByText("Bühne");
    for (const [id, title] of [
      ["a", "A"],
      ["b", "B"],
      ["c", "C"],
    ]) {
      const link = within(card(title)).getByRole("link");
      expect(link.getAttribute("href")).toBe(`/szenen/${id}`);
    }
    expect(screen.queryAllByRole("button", { name: /verschieben$/ })).toEqual(
      [],
    );
  });

  it("gives every scene a drag handle named after it, hidden ones too, while sorting", async () => {
    renderPage();
    await startSorting();

    await screen.findByText("Bühne");
    for (const title of ["A", "B", "C"]) {
      const handle = within(card(title)).getByRole("button", {
        name: `„${title}“ verschieben`,
      });
      expect(handle.getAttribute("aria-disabled")).toBe("false");
    }
  });

  it("L1: the live scene has no handle", async () => {
    renderPage();
    await startSorting();

    await screen.findByText("Bühne");
    expect(
      screen.queryByRole("button", { name: "„Bühne“ verschieben" }),
    ).toBeNull();
    expect(
      screen.getAllByRole("button", { name: /verschieben$/ }),
    ).toHaveLength(3);
  });

  it("opens no scene while sorting, and links again once done", async () => {
    renderPage();
    await startSorting();

    expect(within(card("A")).queryByRole("link")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Fertig" }));
    expect(within(card("A")).getByRole("link")).toBeTruthy();
  });

  it("offers no sorting for a single scene after the live one", async () => {
    renderPage(SCENES.slice(0, 2));

    await screen.findByText("A");
    expect(
      screen.queryByRole("button", { name: "Reihenfolge ändern" }),
    ).toBeNull();
  });

  it("S11: marks a hidden scene and only that one", async () => {
    renderPage();

    await screen.findByText("Bühne");
    expect(within(card("B")).queryByText("ausgeblendet")).not.toBeNull();
    expect(screen.getAllByText("ausgeblendet")).toHaveLength(1);
  });

  it("shows the newest frame as a lazy thumbnail", async () => {
    renderPage([makeScene({ id: "garten", title: "Wiese", thumb_index: 99 })]);

    await screen.findByText("Wiese");
    const image = await thumbOf("Wiese");
    expect(image.getAttribute("src")).toBe(
      "/api/scenes/garten/frames/99/thumb?w=160&v=1793516400000",
    );
    expect(image.getAttribute("loading")).toBe("lazy");
  });

  it("shows the thumbnail turned as the player turns frames", async () => {
    renderPage(
      [makeScene({ id: "garten", title: "Wiese", thumb_index: 99 })],
      270,
    );

    await screen.findByText("Wiese");
    const image = await thumbOf("Wiese");
    expect(image.getAttribute("src")).toBe(
      "/api/scenes/garten/frames/99/thumb?w=160&turn=270&v=1793516400000",
    );
  });
});
