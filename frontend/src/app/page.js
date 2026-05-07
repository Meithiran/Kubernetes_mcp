"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import styles from "./page.module.css";

// ─── API Client ───────────────────────────────

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

async function apiCall(path, options = {}) {
  const token = localStorage.getItem("access_token");
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...options.headers,
    },
    ...options,
  });
  if (!res.ok) {
    if (res.status === 401) {
      localStorage.removeItem("access_token");
      localStorage.removeItem("refresh_token");
      if (typeof window !== "undefined") window.location.reload();
    }
    const err = await res.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(err.detail || "Request failed");
  }
  return res.json();
}

// ─── Components ───────────────────────────────

function ToolBadge({ tool }) {
  const labels = {
    k8s_deploy: "🚀 Deployed",
    k8s_pod_status: "📊 Pod Status",
    k8s_fetch_logs: "📄 Logs Fetched",
    k8s_scale: "⚖️ Scaled",
    k8s_list_deployments: "📋 Listed",
  };
  return (
    <span className={styles.toolBadge}>
      {labels[tool] || `🔧 ${tool}`}
    </span>
  );
}

function Message({ msg }) {
  const isUser = msg.role === "user";
  const isLoading = msg.loading;

  return (
    <div className={`${styles.messageRow} ${isUser ? styles.userRow : styles.aiRow}`}>
      {!isUser && (
        <div className={styles.avatar}>
          <span>AI</span>
        </div>
      )}
      <div className={`${styles.bubble} ${isUser ? styles.userBubble : styles.aiBubble}`}>
        {isLoading ? (
          <div className={styles.typingDots}>
            <span /><span /><span />
          </div>
        ) : (
          <>
            <p className={styles.messageText}>{msg.content}</p>
            {msg.tools_used && msg.tools_used.length > 0 && (
              <div className={styles.toolsRow}>
                {msg.tools_used.map((t, i) => <ToolBadge key={i} tool={t} />)}
              </div>
            )}
            <span className={styles.timestamp}>
              {new Date(msg.created_at || Date.now()).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </span>
          </>
        )}
      </div>
    </div>
  );
}

function Sidebar({ sessions, activeId, onSelect, onNew, collapsed, onToggle }) {
  return (
    <>
      <div
        className={`${styles.overlay} ${collapsed ? "" : styles.overlayVisible}`}
        onClick={onToggle}
      />
      <aside className={`${styles.sidebar} ${collapsed ? styles.sidebarCollapsed : ""}`}>
        <div className={styles.sidebarHeader}>
          <h2 className={styles.sidebarTitle}>Chats</h2>
          <button className={styles.iconBtn} onClick={onToggle} aria-label="Close sidebar">
            ✕
          </button>
        </div>
        <button className={styles.newChatBtn} onClick={onNew}>
          + New Chat
        </button>
        <nav className={styles.sessionList}>
          {sessions.map((s) => (
            <button
              key={s.id}
              className={`${styles.sessionItem} ${s.id === activeId ? styles.sessionActive : ""}`}
              onClick={() => { onSelect(s.id); onToggle(); }}
            >
              <span className={styles.sessionTitle}>{s.title || "Untitled Chat"}</span>
              <span className={styles.sessionMeta}>{s.message_count} msgs</span>
            </button>
          ))}
          {sessions.length === 0 && (
            <p className={styles.emptyHint}>No chats yet. Start a new one!</p>
          )}
        </nav>
      </aside>
    </>
  );
}

function AuthModal({ onSuccess }) {
  const [mode, setMode] = useState("login");
  const [form, setForm] = useState({ email: "", password: "", username: "" });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async () => {
    setLoading(true);
    setError("");
    try {
      if (mode === "register") {
        await apiCall("/auth/register", {
          method: "POST",
          body: JSON.stringify({ email: form.email, password: form.password, username: form.username }),
        });
        setMode("login");
        setError("Registered! Please log in.");
      } else {
        const data = await apiCall("/auth/login", {
          method: "POST",
          body: JSON.stringify({ email: form.email, password: form.password }),
        });
        localStorage.setItem("access_token", data.access_token);
        localStorage.setItem("refresh_token", data.refresh_token);
        onSuccess();
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className={styles.authOverlay}>
      <div className={styles.authCard}>
        <div className={styles.authLogo}>
          <span className={styles.logoIcon}>⬡</span>
          <h1 className={styles.authTitle}>DevBot</h1>
          <p className={styles.authSub}>AI-powered Kubernetes assistant</p>
        </div>
        <div className={styles.authTabs}>
          <button className={mode === "login" ? styles.tabActive : styles.tab} onClick={() => setMode("login")}>Login</button>
          <button className={mode === "register" ? styles.tabActive : styles.tab} onClick={() => setMode("register")}>Register</button>
        </div>
        {mode === "register" && (
          <input
            className={styles.input}
            placeholder="Username"
            value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })}
          />
        )}
        <input
          className={styles.input}
          type="email"
          placeholder="Email"
          value={form.email}
          onChange={(e) => setForm({ ...form, email: e.target.value })}
        />
        <input
          className={styles.input}
          type="password"
          placeholder="Password"
          value={form.password}
          onChange={(e) => setForm({ ...form, password: e.target.value })}
          onKeyDown={(e) => e.key === "Enter" && submit()}
        />
        {error && <p className={styles.authError}>{error}</p>}
        <button className={styles.authBtn} onClick={submit} disabled={loading}>
          {loading ? "Please wait..." : mode === "login" ? "Sign In" : "Create Account"}
        </button>
      </div>
    </div>
  );
}

const SUGGESTIONS = [
  "Show running pods in default namespace",
  "Deploy backend to Kubernetes with image nginx:latest",
  "Get logs for service frontend",
  "List all deployments",
  "Scale backend to 3 replicas",
];

// ─── Main App ─────────────────────────────────

export default function Home() {
  const [authed, setAuthed] = useState(false);
  const [sessions, setSessions] = useState([]);
  const [activeSessionId, setActiveSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const bottomRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    const token = localStorage.getItem("access_token");
    if (token) setAuthed(true);
  }, []);

  useEffect(() => {
    if (authed) loadSessions();
  }, [authed]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const loadSessions = async () => {
    try {
      const data = await apiCall("/chat/sessions");
      setSessions(data);
    } catch (e) {
      console.error(e);
    }
  };

  const loadSession = async (id) => {
    setActiveSessionId(id);
    try {
      const data = await apiCall(`/chat/sessions/${id}`);
      setMessages(data.messages);
    } catch (e) {
      console.error(e);
    }
  };

  const newChat = () => {
    setActiveSessionId(null);
    setMessages([]);
    inputRef.current?.focus();
  };

  const sendMessage = useCallback(async (text) => {
    const content = text || input.trim();
    if (!content || sending) return;
    setInput("");
    setSending(true);

    const userMsg = {
      id: `tmp-${Date.now()}`,
      role: "user",
      content,
      created_at: new Date().toISOString(),
    };
    const loadingMsg = {
      id: "loading",
      role: "assistant",
      loading: true,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMsg, loadingMsg]);

    try {
      const data = await apiCall("/chat/send", {
        method: "POST",
        body: JSON.stringify({
          content,
          session_id: activeSessionId,
        }),
      });

      if (!activeSessionId) {
        setActiveSessionId(data.session_id);
        await loadSessions();
      }

      setMessages((prev) =>
        prev.filter((m) => m.id !== "loading").concat(data)
      );
    } catch (e) {
      setMessages((prev) =>
        prev.filter((m) => m.id !== "loading").concat({
          id: `err-${Date.now()}`,
          role: "assistant",
          content: `Error: ${e.message}`,
          created_at: new Date().toISOString(),
        })
      );
    } finally {
      setSending(false);
      inputRef.current?.focus();
    }
  }, [input, sending, activeSessionId]);

  const logout = () => {
    localStorage.removeItem("access_token");
    localStorage.removeItem("refresh_token");
    setAuthed(false);
    setSessions([]);
    setMessages([]);
    setActiveSessionId(null);
  };

  if (!authed) return <AuthModal onSuccess={() => setAuthed(true)} />;

  return (
    <div className={styles.app}>
      <Sidebar
        sessions={sessions}
        activeId={activeSessionId}
        onSelect={loadSession}
        onNew={newChat}
        collapsed={!sidebarOpen}
        onToggle={() => setSidebarOpen((v) => !v)}
      />

      <main className={styles.main}>
        {/* Header */}
        <header className={styles.header}>
          <button className={styles.iconBtn} onClick={() => setSidebarOpen(true)} aria-label="Menu">
            ☰
          </button>
          <div className={styles.headerInfo}>
            <span className={styles.headerTitle}>DevBot</span>
            <span className={styles.statusDot} />
          </div>
          <button className={styles.iconBtn} onClick={logout} title="Logout">⏻</button>
        </header>

        {/* Messages */}
        <div className={styles.messages}>
          {messages.length === 0 && (
            <div className={styles.welcome}>
              <div className={styles.welcomeIcon}>⬡</div>
              <h2 className={styles.welcomeTitle}>What can I help you with?</h2>
              <p className={styles.welcomeSub}>I can deploy, scale, and monitor your Kubernetes services.</p>
              <div className={styles.suggestions}>
                {SUGGESTIONS.map((s, i) => (
                  <button
                    key={i}
                    className={styles.suggestionBtn}
                    onClick={() => sendMessage(s)}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((msg) => (
            <Message key={msg.id} msg={msg} />
          ))}
          <div ref={bottomRef} />
        </div>

        {/* Input */}
        <div className={styles.inputArea}>
          <div className={styles.inputWrapper}>
            <textarea
              ref={inputRef}
              className={styles.textarea}
              placeholder="Ask about your Kubernetes cluster..."
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendMessage();
                }
              }}
              rows={1}
              disabled={sending}
            />
            <button
              className={styles.sendBtn}
              onClick={() => sendMessage()}
              disabled={!input.trim() || sending}
              aria-label="Send"
            >
              {sending ? (
                <span className={styles.spinner} />
              ) : (
                <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor">
                  <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" />
                </svg>
              )}
            </button>
          </div>
          <p className={styles.hint}>Press Enter to send · Shift+Enter for new line</p>
        </div>
      </main>
    </div>
  );
}