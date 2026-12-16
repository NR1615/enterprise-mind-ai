import "./amplify-config";

import React from "react";
import ReactDOM from "react-dom/client";
import "aws-amplify/auth/enable-oauth-listener";

import App from "./App";
import "./index.css";

ReactDOM.createRoot(
  document.getElementById("root")!
).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
