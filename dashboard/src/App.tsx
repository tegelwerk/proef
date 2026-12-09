import { FinchAppLayout, type RouteItem } from "@blueskyproject/finch";
import { EditorProvider } from "./state";
import ProjectsPage from "./pages/ProjectsPage";
import WritePage from "./pages/WritePage";
import ReviewPage from "./pages/ReviewPage";
import VersionsPage from "./pages/VersionsPage";
import { PaperModelCalls, PaperSent, PaperSettings, PaperStyle, PaperSummaries } from "./pages/PaperPage";
import SettingsPage from "./pages/SettingsPage";

// The workflow, top to bottom: open a paper, write, review, look back; then what
// the model knows about this paper (kept with the paper), and this browser's settings.
const routes: RouteItem[] = [
  { path: "/", label: "Projects", element: <ProjectsPage /> },
  { path: "/write", label: "Write", element: <WritePage /> },
  {
    path: "/review",
    label: "Review",
    tabs: [
      { path: "remarks", label: "Your remarks", element: <ReviewPage lane="remarks" /> },
      { path: "suggestions", label: "Suggestions", element: <ReviewPage lane="suggestions" /> },
      { path: "compile", label: "Compile fixes", element: <ReviewPage lane="compile" /> },
    ],
  },
  { path: "/versions", label: "Versions", element: <VersionsPage /> },
  {
    path: "/paper",
    label: "Paper",
    tabs: [
      { path: "context", label: "Context", element: <PaperSettings /> },
      { path: "style", label: "House style", element: <PaperStyle /> },
      { path: "summaries", label: "Summaries", element: <PaperSummaries /> },
      { path: "sent", label: "What is sent", element: <PaperSent /> },
      { path: "calls", label: "Model calls", element: <PaperModelCalls /> },
    ],
  },
  { path: "/settings", label: "Settings", element: <SettingsPage /> },
];

export default function App() {
  return (
    <EditorProvider>
      <FinchAppLayout routes={routes} headerTitle="GLOSSY TeX" headerLogoUrl="/glossy-tex.svg" />
    </EditorProvider>
  );
}
