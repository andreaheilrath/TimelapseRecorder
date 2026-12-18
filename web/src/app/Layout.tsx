import { cn } from "cn";
import { ChevronLeft } from "lucide-react";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useState } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { PageOutlet } from "@/app/PageOutlet";
import { TABS, backOf } from "@/app/tabs";
import { BELOW_STATUS } from "@/shared/paths";
import { Button } from "@/components/ui/button";
import { Toaster } from "@/components/ui/sonner";
import { useConnection } from "@/shared/api/events";
import { EASE_OUT, SNAPPY } from "@/shared/motion/tokens";

export function Layout() {
  const { pathname } = useLocation();
  const { above, below } = useScrollEdges();
  return (
    <div className="mx-auto min-h-dvh max-w-xl pb-[calc(4rem+env(safe-area-inset-bottom))]">
      {/* Stays at the top; the pages scroll and slide beneath it. A hairline
          once something lies under it, as on iOS. As a home-screen web app
          the page starts under the status bar (black-translucent in
          index.html): the inset keeps the title below the clock. */}
      <header
        className={cn(
          "sticky top-0 z-30 box-content flex h-14 items-center justify-between border-b bg-background/80 px-4 pt-[env(safe-area-inset-top)] backdrop-blur-md transition-colors duration-300",
          above ? "border-border" : "border-transparent",
        )}
      >
        <HeaderTitle pathname={pathname} />
        <ConnectionIndicator />
      </header>
      <main>
        <PageOutlet />
      </main>
      {/* Above the pages, which lift themselves while one slides in. Like
          the header: the pages show through, and a hairline while more of
          the page lies beneath it. */}
      <nav
        className={cn(
          "fixed inset-x-0 bottom-0 z-20 border-t bg-background/80 pb-[env(safe-area-inset-bottom)] backdrop-blur-md transition-colors duration-300",
          below ? "border-border" : "border-transparent",
        )}
      >
        <div className="relative mx-auto grid max-w-xl grid-cols-4">
          <TabPill index={TABS.findIndex(({ to }) => isTabOf(to, pathname))} />
          {TABS.map(({ to, label, Icon }) => (
            <NavLink
              key={to}
              to={to}
              // Szenen stays marked on a scene's page.
              end={to === "/"}
              // Tapping the tab one is on goes back to its top, as on iOS.
              onClick={() => {
                if (pathname === to)
                  window.scrollTo({ top: 0, behavior: "smooth" });
              }}
              className={({ isActive }) =>
                cn(
                  "group relative flex h-16 flex-col items-center justify-center gap-1 text-xs transition-colors duration-300",
                  isActive ? "text-primary" : "text-muted-foreground",
                )
              }
            >
              <Icon
                className="relative size-5 transition-transform duration-150 group-active:scale-90 motion-reduce:transition-none"
                aria-hidden
              />
              <span className="relative">{label}</span>
            </NavLink>
          ))}
        </div>
      </nav>
      {/* At the top: the tab bar covers the bottom. */}
      {/* Below the status bar in the home-screen app (black-translucent);
          sonner's own offsets (24 px, 16 px on phones) ignore the inset. */}
      <Toaster
        position="top-center"
        offset={{ top: "calc(env(safe-area-inset-top) + 24px)" }}
        mobileOffset={{ top: "calc(env(safe-area-inset-top) + 16px)" }}
      />
    </div>
  );
}

/** Whether `pathname` belongs to the tab at `to`; Szenen owns its scenes. */
function isTabOf(to: string, pathname: string) {
  return to === "/"
    ? pathname === "/" || BELOW_STATUS.includes(pathname)
    : pathname === to || pathname.startsWith(`${to}/`);
}

/**
 * One pill for the bar, one column wide, gliding sideways to the tab at
 * `index`. Moved by its index rather than measured (layoutId): the bar is
 * fixed while the page scroll jumps on a tab change, and a measured glide
 * took that jump along and came in from above or below.
 */
function TabPill({ index }: { index: number }) {
  if (index < 0) return null;
  return (
    <m.span
      aria-hidden
      className="absolute inset-y-0 left-0 w-1/4"
      initial={false}
      animate={{ x: `${index * 100}%` }}
      transition={SNAPPY}
    >
      <span className="absolute inset-x-3 inset-y-2 rounded-2xl bg-primary/12" />
    </m.span>
  );
}

/**
 * "Zeitmaschine" on a tab; below one, the way back to it, where it can
 * not scroll away. The two fade into each other.
 */
function HeaderTitle({ pathname }: { pathname: string }) {
  const back = backOf(pathname);
  return (
    <div className="grid min-w-0 items-center">
      <AnimatePresence initial={false}>
        <m.div
          key={back ? back.to : "title"}
          className="col-start-1 row-start-1"
          initial={{ opacity: 0, x: back ? 8 : -8 }}
          animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0, transition: { duration: 0.12 } }}
          transition={{ duration: 0.28, ease: EASE_OUT }}
        >
          {back ? (
            <Button variant="ghost" asChild className="-ml-3">
              <Link to={back.to}>
                <ChevronLeft />
                {back.label}
              </Link>
            </Button>
          ) : (
            <h1 className="font-heading text-xl">Zeitmaschine</h1>
          )}
        </m.div>
      </AnimatePresence>
    </div>
  );
}

/**
 * Whether some of the page lies above the window (under the header) or
 * below it (under the tab bar). Also checked when the page grows or
 * shrinks without a scroll, e.g. as a list loads.
 */
function useScrollEdges() {
  const [edges, setEdges] = useState({ above: false, below: false });
  useEffect(() => {
    const update = () => {
      const page = document.documentElement;
      const above = window.scrollY > 0;
      const below = window.scrollY + window.innerHeight < page.scrollHeight - 1;
      setEdges((old) =>
        old.above === above && old.below === below ? old : { above, below },
      );
    };
    update();
    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    const sizes = new ResizeObserver(update);
    sizes.observe(document.body);
    return () => {
      window.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
      sizes.disconnect();
    };
  }, []);
  return edges;
}

function ConnectionIndicator() {
  const connected = useConnection() === "connected";
  return (
    <span
      role="status"
      className="flex items-center gap-2 text-xs text-muted-foreground"
    >
      <span
        aria-hidden
        className={cn(
          "size-2 rounded-full transition-colors duration-500",
          connected ? "bg-ok" : "animate-breathe bg-primary",
        )}
      />
      {connected ? "Verbunden" : "Verbinde …"}
    </span>
  );
}
