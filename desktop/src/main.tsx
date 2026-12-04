import React from "react";
import { createRoot } from "react-dom/client";
import { getCurrentWindow } from "@tauri-apps/api/window";
import App from "./App";
import SettingsWindow from "./Settings";
import { inTauri } from "./api";
import "./styles.css";

/** A rendering error shows what failed and a way back, never a blank window. */
class ErrorBoundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="crashed">
        <p><b>{this.state.error.message}</b></p>
        <button onClick={() => location.reload()}>Reload</button>
      </div>
    );
  }
}

// The Settings window loads the same page; its label says which window this is.
const label = inTauri ? getCurrentWindow().label : location.hash.slice(1);
const settings = label === "settings";
if (settings) document.documentElement.classList.add("settings-page");

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>{settings ? <SettingsWindow /> : <App />}</ErrorBoundary>
  </React.StrictMode>,
);
