import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import type { Status } from "@/shared/api/generated";
import { makeStatus } from "@/test/status";
import { StatusView } from "./StatusPage";

function renderView(status: Status) {
  render(
    <MemoryRouter>
      <StatusView status={status} />
    </MemoryRouter>,
  );
}

/** The recorder row, a link to the scenes page. */
function recorderRow() {
  return screen.getByText("Recorder").closest("a") as HTMLElement;
}

describe("status page", () => {
  it.each([
    ["recording", true, "Nimmt auf"],
    ["no_live_scene", true, "Keine Aufnahme"],
    ["disk_low", true, "Speicher voll"],
    ["disk_error", true, "Speicher unlesbar"],
    ["camera_error", true, "Kamerafehler"],
    ["write_error", true, "Schreibfehler"],
    ["error", true, "Fehler"],
    ["stopped", true, "Beendet"],
    // A clean exit stops rewriting the file; it is not a hang.
    ["stopped", false, "Beendet"],
    ["recording", false, "Recorder antwortet nicht"],
    [null, false, "Recorder antwortet nicht"],
    [null, true, "Unbekannt"],
    // A newer recorder's state is shown as it is.
    ["warming_up", true, "warming_up"],
    // The scene is resumed before the recorder's next step says so.
    ["paused", true, "Nimmt auf"],
  ])("state %s, reporting %s shows %s", (state, reporting, text) => {
    renderView(makeStatus({ state, reporting }));

    expect(
      screen.queryByText(text, { selector: "[data-slot=badge]" }),
    ).not.toBeNull();
  });

  it("leads to the guide from a row at the end", () => {
    renderView(makeStatus());

    const row = screen.getByRole("link", { name: "Anleitung" });
    expect(row.getAttribute("href")).toBe("/anleitung");
    expect(screen.getAllByRole("link").at(-1)).toBe(row);
  });

  it("sums the recorder up in one row that leads to the Recorder tab", () => {
    renderView(makeStatus());

    expect(recorderRow().getAttribute("href")).toBe("/recorder");
    expect(recorderRow().textContent).toContain("letzte Aufnahme vor 12 s");
    // Scene, interval and controls are on the Recorder tab.
    expect(screen.queryByText("Garten")).toBeNull();
    expect(screen.queryAllByRole("button")).toEqual([]);
  });

  it.each([
    [{ live_scene_id: null, live_scene_title: null }, "keine Live-Szene"],
    [{ last_capture_age_s: null }, "noch keine Aufnahme"],
  ])("without a capture to date the row says so (%j)", (recorder, text) => {
    renderView(makeStatus(recorder));

    expect(recorderRow().textContent).toContain(text);
  });

  it.each([
    // The scene is paused before the recorder's next step says so.
    ["recording", true, "Pausiert", "letzte Aufnahme vor 12 s"],
    ["paused", true, "Pausiert", "letzte Aufnahme vor 12 s"],
    // Without the recorder the scene alone tells it.
    [
      "recording",
      false,
      "Recorder antwortet nicht",
      "pausiert · letzte Aufnahme vor 12 s",
    ],
  ])(
    "L10: paused, state %s, reporting %s: %s, %s",
    (state, reporting, badge, text) => {
      renderView(makeStatus({ state, reporting, paused: true }));

      expect(
        within(recorderRow()).getByText(badge, {
          selector: "[data-slot=badge]",
        }),
      ).not.toBeNull();
      expect(recorderRow().textContent).toContain(text);
      expect(recorderRow().textContent).not.toContain(`pausiert · ${text}`);
    },
  );

  it("shows the forecast", () => {
    renderView(makeStatus());

    expect(screen.queryByText("reicht noch für 4 Tage")).not.toBeNull();
  });
});
