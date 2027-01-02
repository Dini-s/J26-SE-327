import Settings from "../pages/Settings";
import DashboardOverview from "../pages/DashboardOverview";
import TraceabilityOverview from "../pages/TraceabilityOverview";
import TraceabilityGraph from "../pages/TraceabilityGraph";
import TraceabilityLink from "../pages/TraceabilityLink";
import TraceabilityChanges from "../pages/TraceabilityChanges";
import TraceabilityAnalytics from "../pages/TraceabilityAnalytics";
import TraceabilityLabeling from "../pages/TraceabilityLabeling";
import KnowledgeGraph from "../pages/KnowledgeGraph";
import RepositoryAgentOverView from "../pages/RepositoryAgent/RepositoryAgentOverView";
import Repositories from "../pages/RepositoryAgent/Repositories";
import EvolutionOverview from "../pages/RepositoryAgent/EvolutionOverview";
import RiskModules from "../pages/RepositoryAgent/RiskModels";
import ArchitectureVisualization from "../pages/RepositoryAgent/ArchitectureVisualization";
import ArchitectureIssues from "../pages/RepositoryAgent/ArchitectureIssues";
import Dependencies from "../pages/RepositoryAgent/Dependencies";


// Shared by the router and sidebar so unfinished items never navigate to missing pages.
export const pageRoutes = [
  { path: "/settings", Component: Settings },
  { path: "/overview", Component: DashboardOverview },
  { path: "/traceability", Component: TraceabilityOverview },
  { path: "/traceability/graph", Component: TraceabilityGraph },
  { path: "/traceability/link", Component: TraceabilityLink },
  { path: "/traceability/changes", Component: TraceabilityChanges },
  { path: "/traceability/analytics", Component: TraceabilityAnalytics },
  { path: "/traceability/labeling", Component: TraceabilityLabeling },
  { path: "/knowledge-graph", Component: KnowledgeGraph },
  // Component 2 (Repository Intelligence) pages, same paths as on the C2 branch.
  { path: "/repository", Component: RepositoryAgentOverView },
  { path: "/repository-agent/repository", Component: Repositories },
  { path: "/repository-agent/evolution", Component: EvolutionOverview },
  { path: "/repository-agent/riskModule", Component: RiskModules },
  { path: "/repository-agent/architecture", Component: ArchitectureVisualization },
  { path: "/repository-agent/architecture/issues", Component: ArchitectureIssues },
  { path: "/repository-agent/dependencies", Component: Dependencies },
];
