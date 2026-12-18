import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter, Route, Routes } from "react-router";
import { Toaster } from "sonner";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import { makeScene } from "@/test/scenes";
import { fakeServer, json } from "@/test/server";
import { SceneDetailPage } from "./SceneDetailPage";

/**
 * The page of the scene `garten`, with Szenen to go back to; a delete is
 * answered with `answer`. Returns what it sends besides reading.
 */
function renderPage(answer: () => Response = () => json({ id: "garten" })) {
  const requests = fakeServer((request) => {
    if (request.method === "GET") return json([makeScene()]);
    if (request.method === "DELETE") return answer();
    return json({ id: "garten" });
  });
  render(
    <Provider store={makeStore()}>
      <MemoryRouter initialEntries={["/szenen/garten"]}>
        <Routes>
          <Route path="/szenen/:id" element={<SceneDetailPage />} />
          <Route path="/szenen" element={<p>Szenenliste</p>} />
        </Routes>
      </MemoryRouter>
      <Toaster />
    </Provider>,
  );
  const sent = () =>
    requests
      .filter(({ method }) => method !== "GET")
      .map(({ method, url }) => `${method} ${new URL(url).pathname}`);
  return { user: userEvent.setup(), sent };
}

async function findToast(text: string): Promise<HTMLElement> {
  const found = await screen.findByText(text);
  return found.closest("[data-sonner-toast]") as HTMLElement;
}

describe("deleting a scene", () => {
  it("says it goes to the trash, where it can be restored", async () => {
    renderPage();

    const remove = await screen.findByRole("button", { name: "Löschen" });
    expect(remove.getAttribute("aria-disabled")).toBe("false");
    expect(
      document.getElementById(remove.getAttribute("aria-describedby")!)
        ?.textContent,
    ).toMatch(/Papierkorb.*wiederherstellen/);
  });

  it("moves it to the trash at once, back to Szenen, with Rückgängig", async () => {
    const { user, sent } = renderPage();

    await user.click(await screen.findByRole("button", { name: "Löschen" }));

    expect(await screen.findByText("Szenenliste")).not.toBeNull();
    const toast = await findToast("„Garten“ liegt im Papierkorb.");
    expect(sent()).toEqual(["DELETE /api/scenes/garten"]);

    await user.click(within(toast).getByRole("button", { name: "Rückgängig" }));

    await waitFor(() =>
      expect(sent()).toEqual([
        "DELETE /api/scenes/garten",
        "POST /api/trash/garten/restore",
      ]),
    );
    expect(await screen.findByText("Wiederhergestellt.")).not.toBeNull();
  });

  it("stays and shows the server's reason when it refuses", async () => {
    const { user } = renderPage(() =>
      json({ detail: "Die Live-Szene kann nicht gelöscht werden." }, 409),
    );

    await user.click(await screen.findByRole("button", { name: "Löschen" }));

    expect(
      await screen.findByText("Die Live-Szene kann nicht gelöscht werden."),
    ).not.toBeNull();
    expect(screen.queryByText("Szenenliste")).toBeNull();
  });
});
