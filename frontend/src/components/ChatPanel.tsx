import { useEffect, useRef, useState } from "react";
import { ChatWebSocket, ServerMessage } from "../api/ws";
import MessageList from "./MessageList";
import MessageInput from "./MessageInput";

export interface ToolEvent {
  tool_name: string;
  args?: Record<string, unknown>;
  result_preview?: string;
  status: "running" | "done" | "error";
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  streaming: boolean;
  tools: ToolEvent[];
}

interface Props {
  sessionId: string;
}

export default function ChatPanel({ sessionId }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const wsRef = useRef<ChatWebSocket | null>(null);

  useEffect(() => {
    const ws = new ChatWebSocket(sessionId);
    wsRef.current = ws;

    ws.onMessage((msg: ServerMessage) => {
      switch (msg.type) {
        case "tool_start": {
          // Update the last assistant message's tools
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last?.role === "assistant") {
              const newTool: ToolEvent = {
                tool_name: msg.tool_name,
                args: msg.args,
                status: "running",
              };
              updated[updated.length - 1] = {
                ...last,
                tools: [...last.tools, newTool],
              };
            }
            return updated;
          });
          break;
        }

        case "tool_end": {
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last?.role === "assistant") {
              const tools = last.tools.map((t) =>
                t.tool_name === msg.tool_name && t.status === "running"
                  ? {
                      ...t,
                      result_preview: msg.result_preview,
                      status: (msg.error ? "error" : "done") as ToolEvent["status"],
                    }
                  : t
              );
              updated[updated.length - 1] = { ...last, tools };
            }
            return updated;
          });
          break;
        }

        case "token": {
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last?.role === "assistant" && last.streaming) {
              updated[updated.length - 1] = {
                ...last,
                content: last.content + msg.content,
              };
            }
            return updated;
          });
          break;
        }

        case "done": {
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last?.role === "assistant") {
              updated[updated.length - 1] = { ...last, streaming: false };
            }
            return updated;
          });
          setIsStreaming(false);
          break;
        }

        case "error": {
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last?.role === "assistant") {
              updated[updated.length - 1] = {
                ...last,
                content: last.content + `\n\n⚠️ ${msg.message}`,
                streaming: false,
              };
            }
            return updated;
          });
          setIsStreaming(false);
          break;
        }
      }
    });

    return () => ws.disconnect();
  }, [sessionId]);

  const handleSend = (content: string) => {
    if (!content.trim() || isStreaming) return;

    // Add user message
    const userMsg: ChatMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content,
      streaming: false,
      tools: [],
    };

    // Add empty assistant message ready to stream into
    const assistantMsg: ChatMessage = {
      id: crypto.randomUUID(),
      role: "assistant",
      content: "",
      streaming: true,
      tools: [],
    };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    setIsStreaming(true);
    wsRef.current?.send(content);
  };

  return (
    <div className="flex flex-col h-full">
      <MessageList messages={messages} />
      <MessageInput onSend={handleSend} isStreaming={isStreaming} />
    </div>
  );
}
