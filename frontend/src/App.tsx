import { Link, Navigate, Outlet, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import { ErrorNotice } from "./components/ErrorNotice";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { AuthPage } from "./pages/AuthPage";
import { DashboardPage } from "./pages/DashboardPage";

export function App() {
  const { status, error, retry } = useAuth();

  if (status === "loading") {
    return <main className="page"><p className="muted" role="status">Loading…</p></main>;
  }
  if (status === "error") {
    return <main className="page"><ErrorNotice error={error} onRetry={retry} /></main>;
  }
  if (status === "signed-out") {
    return (
      <Routes>
        <Route path="/login" element={<AuthPage key="login" mode="login" />} />
        <Route path="/register" element={<AuthPage key="register" mode="register" />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/links/:slug" element={<AnalyticsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

function Layout() {
  const { user, logout } = useAuth();
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="wordmark">URL Shortener</Link>
          <span className="topbar-user">{user?.username}</span>
          <button type="button" className="button button-small" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </header>
      <Outlet />
    </>
  );
}
