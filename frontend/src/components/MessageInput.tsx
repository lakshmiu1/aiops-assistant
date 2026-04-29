import { KeyboardEvent, useRef, useState } from "react";

interface Props {
  onSend: (content: string) => void;
  isStreaming: boolean;
}

export default function MessageInput({ onSend, isStreaming }: Props) {
  const [value, setValue] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const submit = () => {
    const trimmed = value.trim();
    if (!trimmed || isStreaming) return;
    onSend(trimmed);
    setValue("");
    // Reset height
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
  };

  const handleInput = () => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  };

  return (
    <div className="shrink-0 px-4 py-3 border-t border-gray-800 bg-gray-900">
      <div className="flex items-end gap-2 max-w-4xl mx-auto">
        <textarea
          ref={textareaRef}
          rows={1}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={handleKeyDown}
          onInput={handleInput}
          disabled={isStreaming}
          placeholder={isStreaming ? "Waiting for response…" : "Message (Enter to send, Shift+Enter for newline)"}
          className={`
            flex-1 resize-none rounded-xl px-4 py-2.5 text-sm
            bg-gray-800 border border-gray-700 text-gray-100
            placeholder-gray-500 outline-none
            focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500
            disabled:opacity-50 disabled:cursor-not-allowed
            transition-colors
          `}
          style={{ minHeight: "42px" }}
        />
        <button
          onClick={submit}
          disabled={isStreaming || !value.trim()}
          className={`
            shrink-0 px-4 py-2.5 rounded-xl text-sm font-medium
            transition-colors focus:outline-none focus:ring-2 focus:ring-indigo-500
            ${
              isStreaming || !value.trim()
                ? "bg-gray-700 text-gray-500 cursor-not-allowed"
                : "bg-indigo-600 hover:bg-indigo-500 text-white"
            }
          `}
        >
          Send
        </button>
      </div>
    </div>
  );
}
