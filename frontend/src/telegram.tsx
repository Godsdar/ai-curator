import { useEffect, useState } from "react";
import { api } from "./api.ts";
import { useAction } from "./auth.tsx";
import { useLoad } from "./load.ts";
import { Alert } from "./ui.tsx";

const POLL_MS = 2000;

/** Connects the student's Telegram. Nothing is shown when the school has no bot, and also when the
 *  state did not load: this is an extra, not a reason for an error over the list of courses. */
export function Telegram() {
  const state = useLoad(api.telegram);
  const { busy, error, run } = useAction();
  const [link, setLink] = useState<{ url: string; until: number } | null>(null);
  const { data, setData } = state;
  const connected = data?.connected ?? false;

  useEffect(() => {
    if (!link) return;
    let timer: Timer;
    let isOpen = true;
    // The person is in another application now. The page notices by itself that the bot has answered.
    // The next question waits for the previous answer, otherwise a slow network would never bring one.
    const ask = async () => {
      const now = await api.telegram().catch(() => null);
      if (!isOpen) return;
      if (now?.connected) setData(now);
      if (now?.connected || Date.now() > link.until) setLink(null);
      else timer = setTimeout(ask, POLL_MS);
    };
    timer = setTimeout(ask, POLL_MS);
    return () => {
      isOpen = false;
      clearTimeout(timer);
    };
  }, [link, setData]);

  if (!data?.available) return null;
  const connect = () =>
    run(async () => {
      const { url, expires_in } = await api.telegramLink();
      setLink({ url, until: Date.now() + expires_in * 1000 });
    });
  const disconnect = () =>
    run(async () => {
      await api.disconnectTelegram();
      setData({ available: true, connected: false });
    });

  return (
    <section>
      <h2>Уведомления в Telegram</h2>
      <div className="telegram">
        <p role="status">
          {connected
            ? "Подключены. Бот пишет, когда преподаватель ответил на вопрос или проверил работу, и напоминает о сроках."
            : link
              ? "Откройте бота и запустите его кнопкой внизу чата. Ссылка действует 15 минут и подходит только вам."
              : "Бот напишет, когда преподаватель ответит на вопрос или проверит работу, и напомнит о сроках."}
        </p>
        {connected ? (
          <button type="button" className="button-outlined" aria-disabled={busy}
            onClick={() => void disconnect()}>Отключить уведомления</button>
        ) : link ? (
          <a className="button button-link" href={link.url} target="_blank" rel="noreferrer">Открыть Telegram</a>
        ) : (
          <button type="button" className="button-outlined" aria-disabled={busy}
            onClick={() => void connect()}>Подключить Telegram</button>
        )}
        <Alert>{error?.message}</Alert>
      </div>
    </section>
  );
}
