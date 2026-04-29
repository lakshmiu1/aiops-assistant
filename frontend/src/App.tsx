import { useMemo, useState } from "react";
import ChatPanel from "./components/ChatPanel";
import DashboardPage from "./components/DashboardPage";

type Tab = "chat" | "dashboard";

export default function App() {
  const sessionId = useMemo(() => crypto.randomUUID(), []);
  const shortId = sessionId.slice(0, 8);
  const [tab, setTab] = useState<Tab>("chat");

  return (
    <div className="flex flex-col h-full bg-gray-950 text-gray-100">
      {/* Header */}
      <header className="flex items-center gap-3 px-5 py-0 bg-gray-900 border-b border-gray-800 shrink-0">
        <div className="w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse shrink-0" />
        <h1 className="text-sm font-semibold tracking-wide text-gray-200 shrink-0">
          AIOps Monitoring Assistant
        </h1>

        {/* Tab bar */}
        <nav className="flex ml-4">
          {(["chat", "dashboard"] as Tab[]).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`px-4 py-3 text-sm font-medium border-b-2 transition-colors capitalize ${
                tab === t
                  ? "border-indigo-500 text-indigo-400"
                  : "border-transparent text-gray-500 hover:text-gray-300"
              }`}
            >
              {t === "chat" ? "💬 Chat" : "📊 Dashboard"}
            </button>
          ))}
        </nav>

        <span className="ml-auto text-xs text-gray-500 font-mono">
          session:{shortId}
        </span>
      </header>

      {/* Main content */}
      <main className="flex-1 min-h-0">
        {tab === "chat" ? (
          <ChatPanel sessionId={sessionId} />
        ) : (
          <DashboardPage />
        )}
      </main>
    </div>
  );
}
