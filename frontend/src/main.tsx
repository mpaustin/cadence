import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";

class AppErrorBoundary extends React.Component<
  React.PropsWithChildren,
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error("Cadence failed to render", error);
  }

  render() {
    if (this.state.failed) {
      return (
        <main className="startup-error">
          <div className="brand">
            <span className="brand-mark">C</span>
            <span>CADENCE</span>
          </div>
          <h1>Cadence couldn’t open</h1>
          <p>The app encountered an unexpected problem.</p>
          <button
            className="primary-button"
            onClick={() => window.location.reload()}
          >
            Try again <span aria-hidden>↻</span>
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AppErrorBoundary>
      <App />
    </AppErrorBoundary>
  </React.StrictMode>,
);
