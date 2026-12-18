import { render, screen, within } from "@testing-library/react";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import type { RecorderStatus, SceneSummary } from "@/shared/api/generated";
import { makeScene } from "@/test/scenes";
import { fakeServer, json } from "@/test/server";
import { makeStatus } from "@/test/status";
import { RecordingCard } from "./RecordingCard";

const LIVE = makeScene({
  id: "2026-12-01-garten",
  title: "Garten",
  live: true,
  frame_count: 2400,
  real_duration_s: 3 * 86400,
});

function renderCard(
  recorder: Partial<RecorderStatus> = {},
  scenes: SceneSummary[] = [LIVE],
) {
  fakeServer((request) =>
    new URL(request.url).pathname === "/api/status"
      ? json(makeStatus(recorder))
      : json(scenes),
  );
  render(
    <Provider store={makeStore()}>
      <MemoryRouter>
        <RecordingCard />
      </MemoryRouter>
    </Provider>,
  );
  return () => screen.getByRole("region", { name: "Aufnahme" });
}

describe("recording card", () => {
  it("Läuft: scene, live since, frames and interval, as one link to the Recorder tab", async () => {
    const card = renderCard();

    expect(await screen.findByText("Live · seit 3 Tagen")).not.toBeNull();
    expect(screen.getByText("2.400 Bilder · alle 30 s")).not.toBeNull();
    const link = within(card()).getByRole("link", { name: /Garten/ });
    expect(link.getAttribute("href")).toBe("/recorder");
    // Controls and settings are on the Recorder tab.
    expect(within(card()).queryAllByRole("button")).toEqual([]);
  });

  it("Pausiert: says so", async () => {
    renderCard({ state: "paused", paused: true });

    expect(await screen.findByText("Pausiert")).not.toBeNull();
    expect(screen.queryByText(/^Live/)).toBeNull();
  });

  it("Keine Aufnahme: leads to the Recorder tab for a new one", async () => {
    const card = renderCard(
      {
        state: "no_live_scene",
        live_scene_id: null,
        live_scene_title: null,
        interval_s: null,
      },
      [],
    );

    const link = await within(card()).findByRole("link", {
      name: /Keine Aufnahme läuft/,
    });
    expect(link.getAttribute("href")).toBe("/recorder");
    expect(link.textContent).toContain("Neue Aufnahme");
  });

  it("says only that it does not record; the error itself is on the Recorder tab", async () => {
    renderCard({
      reporting: false,
      last_error: "camera: timeout",
      last_error_at: "2026-12-03T14:05:00+01:00",
    });

    expect(await screen.findByText("Recorder antwortet nicht")).not.toBeNull();
    expect(screen.queryByText("camera: timeout")).toBeNull();
  });

  it("shows no state badge while it records", async () => {
    renderCard({
      last_error: "camera: timeout",
      last_error_at: "2026-12-03T14:05:00+01:00",
    });

    await screen.findByText("Live · seit 3 Tagen");
    expect(screen.queryByText("camera: timeout")).toBeNull();
    expect(document.querySelector("[data-slot=badge]")).toBeNull();
  });
});
