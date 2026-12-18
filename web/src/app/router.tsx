import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { Layout } from "@/app/Layout";
import { GuidePage } from "@/features/guide/GuidePage";
import { RecorderPage } from "@/features/recorder/RecorderPage";
import { SceneDetailPage } from "@/features/scenes/SceneDetailPage";
import { ScenesPage } from "@/features/scenes/ScenesPage";
import { StatusPage } from "@/features/status/StatusPage";
import { PlayerPage } from "@/features/system/PlayerPage";
import { SystemPage } from "@/features/system/SystemPage";
import { WlanPage } from "@/features/system/WlanPage";

export function AppRouter() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<StatusPage />} />
          <Route path="szenen" element={<ScenesPage />} />
          <Route path="szenen/:id" element={<SceneDetailPage />} />
          <Route path="recorder" element={<RecorderPage />} />
          {/* The tab's former name, for links and bookmarks. */}
          <Route path="kamera" element={<Navigate to="/recorder" replace />} />
          <Route path="system" element={<SystemPage />} />
          {/* Below Status (BELOW_STATUS): its tab stays marked, the bar
              keeps four. */}
          <Route path="anleitung" element={<GuidePage />} />
          {/* Its former place, for links and bookmarks. */}
          <Route
            path="system/anleitung"
            element={<Navigate to="/anleitung" replace />}
          />
          {/* Below System, so its tab stays marked. */}
          <Route path="system/wlan" element={<WlanPage />} />
          <Route path="system/player" element={<PlayerPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
