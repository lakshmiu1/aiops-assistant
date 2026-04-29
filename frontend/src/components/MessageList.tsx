import { useEffect, useRef } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ChatMessage, ToolEvent } from "./ChatPanel";

interface Props {
  messages: ChatMessage[];
}

function ToolBadge({ tool }: { tool: ToolEvent }) {
  const isRunning = tool.status === "running";
  const isError = tool.status === "error";

  return (
    <div
      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-mono border ${
        isRunning
          ? "bg-blue-950 border-blue-700 text-blue-300"
          : isError
            ? "bg-red-950 border-red-700 text-red-300"
            : "bg-emerald-950 border-emerald-700 text-emerald-300"
      }`}
      title={tool.result_preview}
    >
      {isRunning ? (
        <span className="inline-block w-2.5 h-2.5 rounded-full border-2 border-blue-400 border-t-transparent animate-spin" />
      ) : isError ? (
        <span className="text-red-400">✗</span>
      ) : (
        <span className="text-emerald-400">✓</span>
      )}
      {tool.tool_name}
    </div>
  );
}

export default function MessageList({ messages }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  if (messages.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center text-gray-600 text-sm select-none">
        Ask about your logs or metrics…
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-4 py-4 space-y-4">
      {messages.map((msg) => (
        <div
          key={msg.id}
          className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
        >
          {msg.role === "user" ? (
            <div className="max-w-[75%] px-4 py-2.5 rounded-2xl rounded-tr-sm bg-indigo-600 text-white text-sm whitespace-pre-wrap break-words">
              {msg.content}
            </div>
          ) : (
            <div className="max-w-[85%] space-y-2">
              {/* Tool badges */}
              {msg.tools.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {msg.tools.map((tool, i) => (
                    <ToolBadge key={i} tool={tool} />
                  ))}
                </div>
              )}

              {/* Assistant bubble */}
              {(msg.content || msg.streaming) && (
                <div className="px-4 py-3 rounded-2xl rounded-tl-sm bg-gray-800 border border-gray-700 text-sm text-gray-100">
                  <div className="prose prose-invert prose-sm max-w-none">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>
                      {msg.content}
                    </ReactMarkdown>
                  </div>
                  {msg.streaming && (
                    <span className="inline-block w-0.5 h-4 bg-gray-400 ml-0.5 align-middle animate-pulse" />
                  )}
                </div>
              )}

              {/* Thinking indicator — streaming with no content yet */}
              {msg.streaming && !msg.content && msg.tools.length === 0 && (
                <div className="px-4 py-3 rounded-2xl rounded-tl-sm bg-gray-800 border border-gray-700 text-sm text-gray-500 italic">
                  Thinking…
                </div>
              )}
            </div>
          )}
        </div>
      ))}
      <div ref={bottomRef} />
    </div>
  );
}
