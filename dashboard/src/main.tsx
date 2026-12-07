import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FinchConfigProvider } from "@blueskyproject/finch";
import "@blueskyproject/finch/style.css";
import "pdfjs-dist/web/pdf_viewer.css";
import "./styles.css";
import App from "./App";

const queries = new QueryClient();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queries}>
      <BrowserRouter>
        <FinchConfigProvider config={{}}>
          <App />
        </FinchConfigProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
