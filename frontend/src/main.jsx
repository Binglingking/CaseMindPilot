import React from "react";
import ReactDOM from "react-dom/client";
import { HashRouter } from "react-router-dom";
import App from "./App.jsx";
import "./styles.css";
import "./edition.css";
import { applyTheme, getTheme } from "./theme.js";
import { getUiEdition } from "./uiEdition.js";

const edition = getUiEdition();
document.body.dataset.uiEdition = edition;
const root = ReactDOM.createRoot(document.getElementById("root"));
const workspace = edition === 'classic' ? import('./classic/workspace.jsx') : import('./aurora-workspace.jsx');

workspace.then(({ default: views }) => {
  applyTheme(getTheme());
  root.render(<HashRouter><App views={views} edition={edition} /></HashRouter>);
}).catch(error => {
  console.error('工作区加载失败', error);
  root.render(<div className="card" role="alert">工作区加载失败。 <button type="button" className="ghost" onClick={() => window.location.reload()}>重新加载</button></div>);
});
