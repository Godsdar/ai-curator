import { type ChangeEvent, useEffect, useState } from "react";
import { api, type Chunk, type Material } from "./api.ts";
import { useAction, useAuth } from "./auth.tsx";
import { useLoad } from "./load.ts";
import { Alert, Loaded } from "./ui.tsx";

const MAX_MB = 20;
const POLL_MS = 1500;
const KINDS: Record<Material["kind"], string> = { pdf: "PDF", docx: "DOCX", markdown: "Текст" };

const ERRORS: Record<string, string> = {
  no_text: "В файле нет текста. Скорее всего, это скан: нужен файл, в котором текст можно выделить.",
  broken_file: "Файл повреждён. Откройте его, сохраните заново и загрузите ещё раз.",
  encrypted: "Файл защищён паролем. Снимите защиту и загрузите его ещё раз.",
  too_many_pages: "В файле больше 1000 страниц. Разделите его на части.",
  too_much_text: "В файле слишком много текста. Разделите его на части.",
  too_slow: "Файл обрабатывался слишком долго. Повторите или разделите его на части.",
  file_missing: "Файл пропал с сервера. Удалите запись и загрузите его ещё раз.",
  interrupted: "Обработка прервалась. Повторите её.",
  retries_exhausted: "Обработать не получилось после нескольких попыток. Повторите позже.",
};
// For the others the same file gives the same result.
const WORTH_RETRYING = new Set(["too_slow", "interrupted", "retries_exhausted"]);

export function Materials({ lessonId }: { lessonId: string }) {
  const materials = useLoad(() => api.materials(lessonId));
  const { data, error, reload } = materials;

  useEffect(() => {
    // Every answer is a new object, so the timer starts again until everything is done.
    const waiting = data?.items.some((m) => m.status === "queued" || m.status === "processing");
    if (!waiting || error) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [data, error, reload]);

  return (
    <section>
      <h2>Материалы для куратора</h2>
      <p className="aside">По этим файлам ИИ-куратор будет отвечать на вопросы. Ученики сами файлы не видят.</p>
      <Loaded from={materials}>
        {({ items }) => items.length > 0 && (
          <ul className="rows">
            {items.map((m) => <Row key={m.id} material={m} onChanged={reload} />)}
          </ul>
        )}
      </Loaded>
      <Upload lessonId={lessonId} onUploaded={reload} />
    </section>
  );
}

function Upload({ lessonId, onUploaded }: { lessonId: string; onUploaded: () => void }) {
  const { explain } = useAuth();
  const [current, setCurrent] = useState("");
  const [errors, setErrors] = useState<string[]>([]);

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const files = [...(input.files ?? [])];
    // Otherwise choosing the same file again would not be noticed.
    input.value = "";
    setErrors([]);
    for (const file of files) {
      setCurrent(file.name);
      try {
        if (file.size > MAX_MB * 1024 * 1024) throw new TooLarge();
        await api.uploadMaterial(lessonId, file);
        onUploaded();
      } catch (e) {
        const reason = e instanceof TooLarge ? `Файл больше ${MAX_MB} МБ` : explain(e);
        setErrors((all) => [...all, `${file.name}: ${reason}`]);
      }
    }
    setCurrent("");
  }

  return (
    <div className="upload">
      <label className={current ? "button file file-busy" : "button file"}>
        {current ? `Загружаем: ${current}` : "Загрузить файлы"}
        <input type="file" multiple accept=".pdf,.docx,.md,.markdown,.txt,.srt,.vtt" disabled={current !== ""}
          onChange={(event) => void upload(event)} />
      </label>
      <p className="note">PDF, DOCX, Markdown, текст или субтитры к видео (SRT, VTT), до {MAX_MB} МБ. Из сканов текст не извлекается.</p>
      {errors.map((text) => <Alert key={text}>{text}</Alert>)}
    </div>
  );
}

class TooLarge extends Error {}

function describe(material: Material): string {
  switch (material.status) {
    case "queued": return "В очереди";
    case "processing": return "Обрабатывается";
    case "ready": return `Готово, фрагментов: ${material.chunk_count}`;
    case "failed": return `Ошибка. ${ERRORS[material.error_code ?? ""] ?? "Повторите позже."}`;
  }
}

function Row({ material, onChanged }: { material: Material; onChanged: () => void }) {
  const { busy, error, run } = useAction();
  const [chunks, setChunks] = useState<Chunk[] | null>(null);
  const [asksToDelete, setAsksToDelete] = useState(false);
  const name = material.original_name;

  const act = (action: (id: string) => Promise<unknown>) =>
    run(async () => {
      await action(material.id);
      onChanged();
    });
  const toggleText = () =>
    chunks ? setChunks(null) : void run(async () => setChunks((await api.material(material.id)).chunks));

  return (
    <li className="material">
      <div>
        <p>{name}</p>
        <p className="note">{KINDS[material.kind]}, {formatSize(material.size_bytes)}</p>
      </div>
      <p className={material.status === "failed" ? "note-error" : undefined} role="status">{describe(material)}</p>
      <div className="actions">
        {asksToDelete ? (
          <>
            <button type="button" className="button-outlined" aria-disabled={busy} autoFocus
              aria-label={`Удалить навсегда: ${name}`} onClick={() => void act(api.deleteMaterial)}>Удалить навсегда</button>
            <button type="button" className="button-outlined" onClick={() => setAsksToDelete(false)}>Отмена</button>
          </>
        ) : (
          <>
            {material.status === "ready" && (
              <button type="button" className="button-outlined" aria-expanded={chunks !== null} aria-disabled={busy}
                aria-label={`Извлечённый текст: ${name}`} onClick={toggleText}>
                {chunks ? "Скрыть текст" : "Показать текст"}
              </button>
            )}
            {WORTH_RETRYING.has(material.error_code ?? "") && (
              <button type="button" className="button-outlined" aria-disabled={busy}
                aria-label={`Повторить: ${name}`} onClick={() => void act(api.retryMaterial)}>Повторить</button>
            )}
            <button type="button" className="button-outlined" aria-label={`Удалить: ${name}`}
              onClick={() => setAsksToDelete(true)}>Удалить</button>
          </>
        )}
      </div>
      {error && <Alert>{error.message}</Alert>}
      {chunks && (
        <ol className="chunks">
          {chunks.map((chunk) => (
            <li key={chunk.ordinal}>
              <p className="note">{place(chunk)}</p>
              {/* Plain text on purpose: this is exactly what the curator will read. */}
              <p className="chunk">{chunk.text}</p>
            </li>
          ))}
          {material.chunk_count > chunks.length && (
            <li className="note">Показаны первые {chunks.length} из {material.chunk_count}</li>
          )}
        </ol>
      )}
    </li>
  );
}

function place({ ordinal, heading_path, page_from, page_to }: Chunk): string {
  const pages = page_from === null ? "" : page_from === page_to ? `стр. ${page_from}` : `стр. ${page_from}–${page_to}`;
  return [`Фрагмент ${ordinal}`, pages, heading_path.join(" / ")].filter(Boolean).join(", ");
}

function formatSize(bytes: number): string {
  const kb = bytes / 1024;
  if (kb < 1) return `${bytes} Б`;
  return kb < 1024 ? `${Math.round(kb)} КБ` : `${(kb / 1024).toFixed(1).replace(".", ",")} МБ`;
}
