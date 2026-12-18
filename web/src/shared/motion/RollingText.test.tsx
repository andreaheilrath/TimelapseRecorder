import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RollingText } from "./RollingText";

describe("RollingText", () => {
  it("is plain text until the value changes", () => {
    const { container } = render(<RollingText text="vor 9 s" />);
    expect(container.innerHTML).toBe("vor 9 s");
  });

  it("after a change: reads as the new value, only the changed characters move", () => {
    const { container, rerender } = render(<RollingText text="vor 9 s" />);
    rerender(<RollingText text="vor 10 s" />);
    expect(container.textContent).toBe("vor 10 s");
    // "vor " and " s" stayed; "9" became "10".
    const moving = Array.from(
      container.querySelectorAll("span span"),
      (char) => char.textContent,
    );
    expect(moving).toEqual(["1", "0"]);
  });
});
