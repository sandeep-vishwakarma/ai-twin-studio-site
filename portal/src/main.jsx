import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App.jsx";
import { GlobalChannelProvider } from "./components/shell.jsx";
import "./index.css";
import "./ist.js"; // all dates shown in IST

// Everything auto-refreshes every 5 s so you can watch the agents work.
const queryClient = new QueryClient({ defaultOptions: { queries: { refetchInterval: 5000, staleTime: 2000 } } });

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <GlobalChannelProvider>
          <App />
        </GlobalChannelProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
