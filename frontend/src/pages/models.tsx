import { type FormEvent, useState } from "react";
import { api, type LlmCheck, type LlmModel, type LlmSettings } from "../api.ts";
import { useAction } from "../auth.tsx";
import { type Loading, useLoad } from "../load.ts";
import { Alert, Loaded, PageTitle } from "../ui.tsx";

export function ModelsPage() {
  const settings = useLoad(api.llmSettings);
  return (
    <>
      <PageTitle>Модели</PageTitle>
      <Loaded from={settings}>{(data) => <Models data={data} onSaved={settings.setData} />}</Loaded>
    </>
  );
}

function Models({ data, onSaved }: { data: LlmSettings; onSaved: Loading<LlmSettings>["setData"] }) {
  const { current, missing } = data;
  const { busy, error, run } = useAction();
  const [name, setName] = useState(current.model);
  const [done, setDone] = useState("");
  const chosen = data.available.find((m) => m.model === name) ?? current;

  function save(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      setDone("");
      const saved = await api.chooseModel(chosen);
      onSaved(saved);
      setDone(`Сохранено. Теперь отвечает ${saved.current.model}`);
    });
  }

  return (
    <>
      {missing && (
        <Alert>
          Выбранная модель {missing} сейчас недоступна, вместо неё отвечает {current.model}.
          Верните модель или ключ в настройки сервера либо сохраните другой выбор.
        </Alert>
      )}
      <form className="form form-wide" onSubmit={save}>
        <div className="field">
          <label htmlFor="model">Кто отвечает ученикам</label>
          <select id="model" value={name} aria-describedby="model-place"
            onChange={(e) => { setName(e.target.value); setDone(""); }}>
            {data.available.map((m) => (
              <option key={m.model} value={m.model}>{m.model}, {m.is_external ? "внешняя" : "на сервере школы"}</option>
            ))}
          </select>
        </div>
        {/* Changes with the select, so the price and the way of the texts are known before saving. */}
        <div id="model-place" className="place"><Place model={chosen} /></div>
        <Alert>{error?.message}</Alert>
        <button className="button" aria-disabled={busy}>Сохранить выбор</button>
        <p className="saved" role="status">{done}</p>
      </form>

      <section>
        <h2>Работает ли модель</h2>
        {/* A new model has not been checked yet, so the old result must go. */}
        <Check key={current.model} model={current.model} />
      </section>

      <section>
        <h2>Расходы и ключ</h2>
        <dl className="facts">
          <dt>Потрачено сегодня</dt>
          <dd>{dollars(data.spent_today_usd)} из {dollars(data.daily_limit_usd)}</dd>
          <dt>Ключ внешней модели</dt>
          <dd>{data.has_key ? "Задан" : "Не задан, поэтому внешних моделей в списке нет"}</dd>
        </dl>
        <p className="note">
          Когда дневной лимит исчерпан, внешняя модель не отвечает до следующего дня. Лимит и ключ
          меняют в настройках сервера. Сам ключ здесь не показывается.
        </p>
      </section>
    </>
  );
}

function Place({ model }: { model: LlmModel }) {
  if (!model.is_external) {
    return (
      <p>
        <strong>Тексты остаются в школе.</strong> Модель работает на сервере школы, платить за
        ответы не нужно.
      </p>
    );
  }
  return (
    <>
      <p>
        <strong>Тексты уходят из школы.</strong> Вопросы и работы учеников вместе с отрывками
        материалов отправляются в Anthropic.
      </p>
      <p>
        Перед отправкой почта, телефоны, логины и имена пользователей школы заменяются метками. Имена
        других людей система не узнаёт, они уйдут как есть.
      </p>
      <p>
        Миллион токенов запроса стоит {dollars(model.input_price)}, миллион токенов
        ответа {dollars(model.output_price)}.
      </p>
    </>
  );
}

function Check({ model }: { model: string }) {
  const { busy, error, run } = useAction();
  const [result, setResult] = useState<LlmCheck | null>(null);
  const check = () =>
    run(async () => {
      setResult(null);
      setResult(await api.checkModel());
    });
  return (
    <div className="retry check">
      <p>Короткий запрос к модели {model} и к поиску по материалам. Он может занять до 30 секунд.</p>
      <button type="button" className="button-outlined" aria-disabled={busy} onClick={() => void check()}>
        {busy ? "Проверяем…" : "Проверить"}
      </button>
      <Alert>{error?.message ?? (result && !result.ok && result.message)}</Alert>
      <p className="saved done" role="status">
        {result?.ok && `${result.message}: ${result.model}, ${seconds(result.latency_ms)}`}
      </p>
    </div>
  );
}

/** The server sends decimals as strings, so that no digits are lost. */
function dollars(value: string | number | null) {
  return `$${Number(value).toLocaleString("ru", { maximumFractionDigits: 4 })}`;
}

function seconds(ms: number) {
  return `${(ms / 1000).toLocaleString("ru", { maximumFractionDigits: 1 })} с`;
}
