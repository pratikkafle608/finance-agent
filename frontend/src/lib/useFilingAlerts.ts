import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";

const POLL_MS = 60_000;
/** Fired by the Filings page after marking alerts read, so the badge updates at once. */
export const ALERTS_CHANGED = "filing-alerts:changed";

export function notificationsSupported(): boolean {
  return typeof window !== "undefined" && "Notification" in window;
}

/**
 * The unread SEC filing alert count, refreshed every minute. When it grows
 * and the user has allowed it, a desktop notification is shown too.
 */
export function useFilingAlerts() {
  const [unread, setUnread] = useState(0);
  const previous = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    try {
      const { unread: count } = await api<{ unread: number }>("/api/filings/alerts/unread_count/");
      if (
        previous.current !== null &&
        count > previous.current &&
        notificationsSupported() &&
        Notification.permission === "granted"
      ) {
        const added = count - previous.current;
        new Notification("Selfonomics", {
          body: `${added} new SEC filing${added === 1 ? "" : "s"} by people you track`,
          tag: "filing-alerts",
        });
      }
      previous.current = count;
      setUnread(count);
    } catch {
      // Best effort: the badge just stays as it was.
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    const onChange = () => void refresh();
    window.addEventListener(ALERTS_CHANGED, onChange);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener(ALERTS_CHANGED, onChange);
    };
  }, [refresh]);

  return unread;
}
