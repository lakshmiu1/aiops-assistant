/**
 * ChatWebSocket — typed WebSocket wrapper with exponential-backoff reconnect.
 */

export type ServerMessage =
  | { type: "tool_start"; tool_name: string; args: Record<string, unknown> }
  | { type: "tool_end"; tool_name: string; result_preview: string; error: boolean }
  | { type: "token"; content: string }
  | { type: "done" }
  | { type: "error"; message: string };

type MessageHandler = (msg: ServerMessage) => void;

const BASE_DELAY_MS = 500;
const MAX_DELAY_MS = 30_000;

export class ChatWebSocket {
  private ws: WebSocket | null = null;
  private handler: MessageHandler | null = null;
  private reconnectDelay = BASE_DELAY_MS;
  private shouldReconnect = true;
  private sessionId: string;

  constructor(sessionId: string) {
    this.sessionId = sessionId;
    this._connect();
  }

  private _connect(): void {
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const url = `${protocol}://${window.location.host}/ws/chat/${this.sessionId}`;
    this.ws = new WebSocket(url);

    this.ws.onopen = () => {
      this.reconnectDelay = BASE_DELAY_MS;
    };

    this.ws.onmessage = (event: MessageEvent) => {
      try {
        const msg: ServerMessage = JSON.parse(event.data as string);
        this.handler?.(msg);
      } catch {
        // ignore malformed frames
      }
    };

    this.ws.onclose = () => {
      if (!this.shouldReconnect) return;
      setTimeout(() => this._connect(), this.reconnectDelay);
      this.reconnectDelay = Math.min(this.reconnectDelay * 2, MAX_DELAY_MS);
    };

    this.ws.onerror = () => {
      this.ws?.close();
    };
  }

  send(content: string): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "message", content }));
    }
  }

  onMessage(handler: MessageHandler): void {
    this.handler = handler;
  }

  disconnect(): void {
    this.shouldReconnect = false;
    this.ws?.close();
  }
}
