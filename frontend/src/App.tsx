import { Routes, Route, Navigate } from 'react-router-dom'
import LoginPage from './pages/LoginPage'
import DashboardPage from './pages/DashboardPage'
import WorkflowEditorPage from './pages/WorkflowEditorPage'
import ActivityPage from './pages/ActivityPage'
import ActivityLogsPage from './pages/ActivityLogsPage'
import PromptsPage from './pages/PromptsPage'
import ModelsPage from './pages/ModelsPage'
import StructuredOutputsPage from './pages/StructuredOutputsPage'
import FilesPage from './pages/FilesPage'
import DataSourcesPage from './pages/DataSourcesPage'
import SkillsPage from './pages/SkillsPage'
import ToolsPage from './pages/ToolsPage'
import ConnectorsPage from './pages/ConnectorsPage'
import MCPOAuthCallback from './components/connectors/MCPOAuthCallback'
import AgentsPage from './pages/AgentsPage'
import PlaygroundPage from './pages/PlaygroundPage'
import ApiKeysPage from './pages/ApiKeysPage'
import ApiKeysDetailPage from './pages/ApiKeysDetailPage'
import AppLayout from './components/layout/AppLayout'
import ProtectedRoute from './components/auth/ProtectedRoute'

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/demo" element={<LoginPage demoEntry />} />
      <Route element={<ProtectedRoute><AppLayout /></ProtectedRoute>}>
        <Route path="/" element={<Navigate to="/dashboard" replace />} />
        <Route path="/dashboard" element={<ActivityPage />} />
        <Route path="/logs" element={<ActivityLogsPage />} />
        <Route path="/agents" element={<AgentsPage />} />
        <Route path="/playground" element={<PlaygroundPage />} />
        <Route path="/keys" element={<ApiKeysPage />} />
        <Route path="/keys/:keyId" element={<ApiKeysDetailPage />} />
        <Route path="/workflows" element={<DashboardPage />} />
        <Route path="/workflows/:workflowId/edit" element={<WorkflowEditorPage />} />
        {/* Execution History became Activity Logs; keep old links working. */}
        <Route path="/executions" element={<Navigate to="/logs" replace />} />
        <Route path="/prompts" element={<PromptsPage />} />
        <Route path="/structured-outputs" element={<StructuredOutputsPage />} />
        <Route path="/files" element={<FilesPage />} />
        <Route path="/data-sources" element={<DataSourcesPage />} />
        <Route path="/skills" element={<SkillsPage />} />
        <Route path="/models" element={<ModelsPage />} />
        <Route path="/llms" element={<Navigate to="/models" replace />} />
        <Route path="/tools" element={<ToolsPage />} />
        <Route path="/connectors" element={<ConnectorsPage />} />
        <Route path="/connectors/mcp-callback" element={<MCPOAuthCallback />} />
      </Route>
    </Routes>
  )
}
