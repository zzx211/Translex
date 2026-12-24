import * as React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppProvider } from "./context/AppContext";
import { ToastProvider } from "./components/ui/toast";
import { ModalProviders } from "./components/ui/modals";
import { Shell } from "./components/Shell";
import { OnboardingDialog } from "./components/OnboardingDialog";
import { LibraryPage } from "./pages/LibraryPage";
import { ReaderPage } from "./pages/ReaderPage";
import { SettingsPage } from "./pages/SettingsPage";

export default function App() {
  return (
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <ToastProvider>
        <ModalProviders>
          <AppProvider>
            <Routes>
              <Route
                path="/"
                element={
                  <Shell>
                    <LibraryPage />
                  </Shell>
                }
              />
              <Route
                path="/settings"
                element={
                  <Shell>
                    <SettingsPage />
                  </Shell>
                }
              />
              <Route path="/reader/:documentId" element={<ReaderPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
            <OnboardingDialog />
          </AppProvider>
        </ModalProviders>
      </ToastProvider>
    </BrowserRouter>
  );
}
