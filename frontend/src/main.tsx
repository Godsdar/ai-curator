import { createRoot } from "react-dom/client";
import { App } from "./app.tsx";

const root = document.getElementById("root");
if (!root) throw new Error("Нет элемента #root");
createRoot(root).render(<App />);
