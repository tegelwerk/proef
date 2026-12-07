import { FinchAppLayout, type RouteItem } from "@blueskyproject/finch";
import { EditorProvider } from "./state";
import SetupPage from "./pages/SetupPage";
import ProjectsPage from "./pages/ProjectsPage";
import WritePage from "./pages/WritePage";
import ReviewPage from "./pages/ReviewPage";
import { CompileLog, ContextView, History } from "./pages/LogPage";

const routes: RouteItem[] = [
  { path: "/", label: "Setup", element: <SetupPage /> },
  { path: "/projects", label: "Projects", element: <ProjectsPage /> },
  { path: "/write", label: "Write", element: <WritePage /> },
  { path: "/review", label: "Review", element: <ReviewPage /> },
  {
    path: "/log",
    label: "Log",
    tabs: [
      { path: "compile", label: "Compile", element: <CompileLog /> },
      { path: "versions", label: "Versions", element: <History /> },
      { path: "context", label: "Context", element: <ContextView /> },
    ],
  },
];

export default function App() {
  return (
    <EditorProvider>
      <FinchAppLayout routes={routes} headerTitle="GLOSSY TeX" headerLogoUrl="/glossy-tex.svg" />
    </EditorProvider>
  );
}
