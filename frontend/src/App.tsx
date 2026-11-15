import { lazy, Suspense, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./state/auth";
import { ChatProvider } from "./state/chat";
import Layout from "./components/Layout";
import ChatPage from "./pages/ChatPage";
import LoginPage from "./pages/LoginPage";

// Sections (and the charting library they pull in) load on first visit, so
// the chat, where you land, opens fast.
const SpendingPage = lazy(() => import("./pages/SpendingPage"));
const MarketPage = lazy(() => import("./pages/MarketPage"));
const GoalsPage = lazy(() => import("./pages/GoalsPage"));
const FinancePage = lazy(() => import("./pages/FinancePage"));
const FilingsPage = lazy(() => import("./pages/FilingsPage"));

function Section({ page }: { page: ReactNode }) {
  return <Suspense fallback={<div className="page" aria-busy="true" />}>{page}</Suspense>;
}

function AuthedApp() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="login-page">
        <div className="pulse-dot" aria-label="Loading" />
      </div>
    );
  }
  if (!user) return <LoginPage />;
  return (
    // Keyed by user so signing in as someone else starts from their own chat.
    <ChatProvider key={user.id} userId={user.id}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<ChatPage />} />
          <Route path="spending" element={<Section page={<SpendingPage />} />} />
          <Route path="market" element={<Section page={<MarketPage />} />} />
          <Route path="goals" element={<Section page={<GoalsPage />} />} />
          <Route path="finance" element={<Section page={<FinancePage />} />} />
          <Route path="filings" element={<Section page={<FilingsPage />} />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </ChatProvider>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AuthedApp />
      </AuthProvider>
    </BrowserRouter>
  );
}
