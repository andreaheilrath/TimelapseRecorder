import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { afterEach, describe, expect, it, vi } from "vitest";
import { makeStore } from "@/app/store";
import { formatAge } from "@/features/status/format";
import type { Preview } from "@/shared/api/generated";
import { fakeServer, json } from "@/test/server";
import { LivePicture } from "./LivePicture";

function makePreview(fields: Partial<Preview> = {}): Preview {
  return {
    available: true,
    age_s: 1,
    recorder_state: "recording",
    reporting: true,
    preview_active: true,
    preview_index: 7,
    ...fields,
  };
}

/** answer: the preview, or how the server answers when not with one. */
function renderPage(
  answer: Preview | (() => Response | Promise<Response>) = makePreview(),
) {
  const requests = fakeServer(
    typeof answer === "function" ? answer : () => json(answer),
  );
  const page = render(
    <Provider store={makeStore()}>
      <LivePicture />
    </Provider>,
  );
  const previewRequests = () =>
    requests.filter((r) => new URL(r.url).pathname === "/api/camera/preview")
      .length;
  return { page, requests, previewRequests };
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

afterEach(() => {
  vi.useRealTimers();
  // Back to jsdom's own getter on the prototype.
  delete (document as { visibilityState?: unknown }).visibilityState;
});

describe("live picture", () => {
  it("requests the preview every second while it is visible", async () => {
    vi.useFakeTimers();
    const { previewRequests } = renderPage();

    await act(() => vi.advanceTimersByTimeAsync(3000));

    expect(previewRequests()).toBe(4);
  });

  it("requests no preview while the document is hidden, and resumes when visible", async () => {
    vi.useFakeTimers();
    const { previewRequests } = renderPage();
    await act(() => vi.advanceTimersByTimeAsync(0));

    setVisibility("hidden");
    const before = previewRequests();
    await act(() => vi.advanceTimersByTimeAsync(5000));

    expect(previewRequests()).toBe(before);

    setVisibility("visible");
    await act(() => vi.advanceTimersByTimeAsync(1000));

    expect(previewRequests()).toBe(before + 2);
  });

  it("requests no preview after it is left", async () => {
    vi.useFakeTimers();
    const { page, previewRequests } = renderPage();
    await act(() => vi.advanceTimersByTimeAsync(0));

    page.unmount();
    const before = previewRequests();
    await act(() => vi.advanceTimersByTimeAsync(5000));

    expect(previewRequests()).toBe(before);
  });

  it.each([
    [5, false],
    [6, true],
  ])("a picture %s s old is marked stale: %s", async (ageS, stale) => {
    renderPage(makePreview({ age_s: ageS }));

    await screen.findByRole("img", { name: "Kamerabild" });

    expect(screen.queryByText("Veraltet") !== null).toBe(stale);
  });

  it("marks the picture stale after 5 s without an answer", async () => {
    vi.useFakeTimers();
    let answered = false;
    renderPage(() => {
      if (answered) return new Promise(() => {});
      answered = true;
      return json(makePreview({ age_s: 1 }));
    });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.queryByText("Veraltet")).toBeNull();

    await act(() => vi.advanceTimersByTimeAsync(5000));

    expect(screen.queryByText("Veraltet")).not.toBeNull();
  });

  it("sends no request while the last one is unanswered", async () => {
    vi.useFakeTimers();
    const { previewRequests } = renderPage(() => new Promise(() => {}));

    await act(() => vi.advanceTimersByTimeAsync(3000));

    expect(previewRequests()).toBe(1);
  });

  it("aborts a request unanswered after 5 s and polls again", async () => {
    vi.useFakeTimers();
    const { requests, previewRequests } = renderPage(
      () => new Promise(() => {}),
    );

    await act(() => vi.advanceTimersByTimeAsync(4999));
    expect(requests[0].signal.aborted).toBe(false);
    expect(previewRequests()).toBe(1);

    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(requests[0].signal.aborted).toBe(true);

    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(previewRequests()).toBe(2);
    expect(
      screen.getByText("nicht erreichbar", { exact: false }),
    ).not.toBeNull();
  });

  it("counts the picture's age from when the request was sent", async () => {
    vi.useFakeTimers();
    renderPage(
      () =>
        new Promise((resolve) => {
          setTimeout(() => resolve(json(makePreview({ age_s: 1 }))), 4500);
        }),
    );

    await act(() => vi.advanceTimersByTimeAsync(5000));

    // 1 s old when the server answered, sent 5 s ago.
    expect(screen.getByText(formatAge(6))).not.toBeNull();
    expect(screen.queryByText("Veraltet")).not.toBeNull();
  });

  it.each([
    [
      "the recorder does not report",
      makePreview({ reporting: false }),
      "Der Recorder läuft nicht",
    ],
    [
      "the recorder stopped",
      makePreview({ recorder_state: "stopped" }),
      "Der Recorder läuft nicht",
    ],
    [
      "there is no status",
      makePreview({ recorder_state: null, reporting: false }),
      "Der Recorder läuft nicht",
    ],
    [
      "the camera fails",
      makePreview({ recorder_state: "camera_error" }),
      "Kamerafehler",
    ],
    [
      "no picture exists yet",
      makePreview({ available: false, age_s: null, preview_active: false }),
      "Warte auf das erste Bild",
    ],
    [
      "the service cannot be reached",
      () => Promise.reject(new TypeError("Failed to fetch")),
      "nicht erreichbar",
    ],
    [
      "the service fails",
      () => json({ detail: "Speichern fehlgeschlagen: kein Platz mehr." }, 500),
      "Speichern fehlgeschlagen",
    ],
    [
      "the service fails without a text",
      () => new Response(null, { status: 500 }),
      "Fehler beim Anfordern des Bildes",
    ],
  ])("says so when %s", async (_, preview, text) => {
    renderPage(preview);

    expect(
      await screen.findByText(text, { exact: false }, { timeout: 2000 }),
    ).not.toBeNull();
  });

  it("shows the picture turned and each turn on it", async () => {
    fakeServer(() => json(makePreview()));
    const chosen: number[] = [];
    render(
      <Provider store={makeStore()}>
        <LivePicture turn={90} onTurn={(turn) => chosen.push(turn)} />
      </Provider>,
    );

    const picture = await screen.findByRole("img", { name: "Kamerabild" });
    expect(picture.getAttribute("src")).toBe(
      "/api/camera/preview.jpg?i=7&turn=90",
    );
    const choices = screen.getByRole("group", { name: "Kamerabild drehen" });
    expect(
      within(choices).getByRole("radio", { name: "90° im Uhrzeigersinn" }),
    ).toHaveProperty("checked", true);
    // Each choice shows the picture as recorded, turned by the choice.
    const images = [...choices.querySelectorAll("img")];
    expect(images.map((image) => image.getAttribute("src"))).toEqual(
      Array(4).fill("/api/camera/preview.jpg?i=7"),
    );
    expect(images.map((image) => image.style.transform)).toEqual([
      "rotate(0deg)",
      "rotate(90deg)",
      "rotate(180deg)",
      "rotate(270deg)",
    ]);

    await userEvent.click(
      within(choices).getByRole("radio", {
        name: "270°, also 90° gegen den Uhrzeigersinn",
      }),
    );
    expect(chosen).toEqual([270]);
  });

  it("without a picture shows a symbol for each turn", async () => {
    renderPage(makePreview({ available: false }));
    expect(
      screen.queryByRole("group", { name: "Kamerabild drehen" }),
    ).toBeNull();

    fakeServer(() => json(makePreview({ available: false })));
    render(
      <Provider store={makeStore()}>
        <LivePicture turn={0} onTurn={() => undefined} />
      </Provider>,
    );

    const choices = await screen.findByRole("group", {
      name: "Kamerabild drehen",
    });
    expect(choices.querySelectorAll("img")).toHaveLength(0);
    expect(choices.querySelectorAll("svg")).toHaveLength(4);
  });
});
