import { FinchAppLayout, type RouteItem } from "@blueskyproject/finch";
import { EditorProvider, useEditor } from "./state";
import ProjectsPage from "./pages/ProjectsPage";
import WritePage from "./pages/WritePage";
import ReviewPage from "./pages/ReviewPage";
import PassesPage from "./pages/PassesPage";
import IncomingPage from "./pages/IncomingPage";
import MainPage from "./pages/MainPage";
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
      { path: "passes", label: "Full-paper passes", element: <PassesPage /> },
      { path: "incoming", label: "Incoming reviews", element: <IncomingPage /> },
      { path: "main", label: "Changes on main", element: <MainPage /> },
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

// The open paper's short name (or its name) in the header, before the page title,
// so it is always clear which paper Write, Review and the rest are showing.
function Layout() {
  const ed = useEditor();
  const p = ed.project;
  const title = p ? `proef · ${p.alias || p.name}` : "proef";
  return <FinchAppLayout routes={routes} headerTitle={title} headerLogoUrl="/proef.svg" />;
}

export default function App() {
  return (
    <EditorProvider>
      <Layout />
    </EditorProvider>
  );
}
