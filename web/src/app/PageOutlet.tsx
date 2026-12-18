import { AnimatePresence, type Variants } from "motion/react";
import * as m from "motion/react-m";
import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { useLocation, useOutlet } from "react-router";
import {
  EASE_OUT,
  PUSH,
  type PageEnter,
  PageEnterContext,
  pageEnter,
} from "@/shared/motion/tokens";

/**
 * A tab fades in: no direction, so nothing suggests the pages could be
 * swiped. A page one level deeper slides in from the right over its
 * parent, which drifts left and dims; going back plays it in reverse.
 */
const PAGE: Variants = {
  enter: (enter: PageEnter) =>
    enter === "push"
      ? { x: "100%", opacity: 1, zIndex: 1 }
      : enter === "pop"
        ? { x: "-30%", opacity: 0.4, zIndex: 0 }
        : { opacity: 0 },
  shown: (enter: PageEnter) => ({
    x: 0,
    opacity: 1,
    transition:
      enter === "push" || enter === "pop"
        ? PUSH
        : { duration: 0.24, ease: EASE_OUT },
  }),
  leave: (enter: PageEnter) =>
    enter === "push"
      ? { x: "-30%", opacity: 0.4, zIndex: 0, transition: PUSH }
      : enter === "pop"
        ? { x: "100%", zIndex: 1, transition: PUSH }
        : { opacity: 0, transition: { duration: 0.12 } },
};

/** The route's page, animated in and out as the path changes. */
export function PageOutlet() {
  const { pathname } = useLocation();
  const outlet = useOutlet();
  const [seen, setSeen] = useState<{ path: string; enter: PageEnter }>({
    path: pathname,
    enter: "first",
  });
  if (seen.path !== pathname) {
    setSeen({ path: pathname, enter: pageEnter(seen.path, pathname) });
  }
  const { enter } = seen;
  const stack = useScrollHandoff(pathname, enter);

  return (
    // One grid cell for all pages: the leaving one and the arriving one
    // overlap while they move, and the taller sets the height.
    <div ref={stack} className="grid overflow-x-clip">
      <AnimatePresence initial={false} custom={enter}>
        <m.div
          key={pathname}
          data-page={pathname}
          custom={enter}
          variants={PAGE}
          initial="enter"
          animate="shown"
          exit="leave"
          className="relative col-start-1 row-start-1 bg-background px-4 pb-4"
        >
          <PageEnterContext value={enter}>
            <Kept page={outlet} />
          </PageEnterContext>
        </m.div>
      </AnimatePresence>
    </div>
  );
}

/** The page as it was when it arrived, so it stays itself while it leaves. */
function Kept({ page }: { page: ReactNode }) {
  const [kept] = useState(page);
  return kept;
}

/**
 * A page pushed starts at its top; a tab or a parent gone back to starts
 * where it was left, as on iOS. The leaving page is moved by the same
 * amount, so it does not jump while it slides or fades away.
 */
function useScrollHandoff(pathname: string, enter: PageEnter) {
  const stack = useRef<HTMLDivElement>(null);
  const last = useRef(pathname);
  const positions = useRef(new Map<string, number>());

  useLayoutEffect(() => {
    const from = last.current;
    if (from === pathname) return;
    last.current = pathname;
    const before = window.scrollY;
    positions.current.set(from, before);
    window.scrollTo(
      0,
      enter === "push" ? 0 : (positions.current.get(pathname) ?? 0),
    );
    const shift = window.scrollY - before;
    stack.current
      ?.querySelectorAll<HTMLElement>("[data-page]")
      .forEach((page) => {
        if (page.dataset.page === pathname) return;
        page.style.top = `${(parseFloat(page.style.top) || 0) + shift}px`;
      });
  }, [pathname, enter]);

  return stack;
}
