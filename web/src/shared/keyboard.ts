import { type RefCallback, useCallback } from "react";

/**
 * How much of the layout viewport's bottom the on-screen keyboard hides,
 * in CSS px. iOS Safari keeps the layout viewport (innerHeight) and only
 * shrinks the visual viewport, which it may also scroll down (offsetTop).
 * Where the layout viewport shrinks with the keyboard (Chrome on Android
 * with interactive-widget=resizes-content), innerHeight equals the visual
 * height and the inset is 0: the keyboard is not counted twice.
 */
export function keyboardInset(
  innerHeight: number,
  viewport: { height: number; offsetTop: number },
): number {
  return Math.max(0, innerHeight - viewport.height - viewport.offsetTop);
}

function isField(element: Element | null): element is HTMLElement {
  return (
    element instanceof HTMLInputElement ||
    element instanceof HTMLTextAreaElement
  );
}

/**
 * A ref for an element fixed to the bottom: keeps it above the keyboard.
 * Sets --keyboard-inset (for its bottom) and --visual-height (for its
 * max-height) on the element while it is mounted, and scrolls a focused
 * field in it into view. Without window.visualViewport it does nothing.
 */
export function useKeyboardInset(): RefCallback<HTMLElement> {
  return useCallback((element: HTMLElement | null) => {
    const viewport = window.visualViewport;
    if (element === null || !viewport) return;

    const reveal = () => {
      const focused = document.activeElement;
      if (isField(focused) && element.contains(focused)) {
        focused.scrollIntoView({ block: "nearest" });
      }
    };
    const place = () => {
      const inset = keyboardInset(window.innerHeight, viewport);
      element.style.setProperty("--keyboard-inset", `${inset}px`);
      element.style.setProperty("--visual-height", `${viewport.height}px`);
    };
    // The keyboard comes up after the focus, so once more when it is in.
    const resized = () => {
      place();
      reveal();
    };

    place();
    viewport.addEventListener("resize", resized);
    viewport.addEventListener("scroll", place);
    element.addEventListener("focusin", reveal);
    return () => {
      viewport.removeEventListener("resize", resized);
      viewport.removeEventListener("scroll", place);
      element.removeEventListener("focusin", reveal);
    };
  }, []);
}
