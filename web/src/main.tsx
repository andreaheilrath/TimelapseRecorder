import { LazyMotion, MotionConfig, domAnimation } from "motion/react";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Provider } from "react-redux";
import { AppRouter } from "@/app/router";
import { store } from "@/app/store";
import { sendPhoneTime } from "@/shared/api/clock";
import { startEvents } from "@/shared/api/events";
import "./index.css";

// Here, not in a component: once per page load, whatever renders.
sendPhoneTime(store.dispatch);
startEvents(store.dispatch);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Provider store={store}>
      {/* domAnimation: no layout animations are used. "user": a phone set
          to reduce motion gets fades only, no movement. */}
      <LazyMotion features={domAnimation} strict>
        <MotionConfig reducedMotion="user">
          <AppRouter />
        </MotionConfig>
      </LazyMotion>
    </Provider>
  </StrictMode>,
);
