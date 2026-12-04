import apiClient from './client'

export type ConnectorTransport = 'streamable_http' | 'stdio'
export type ConnectorAuthType = 'none' | 'api_key' | 'connection_string' | 'oauth'
export type ConnectorStatus = 'pending' | 'enabled' | 'error'

export interface CatalogEntry {
  id: string
  display_name: string
  description: string
  transport: ConnectorTransport
  auth_type: ConnectorAuthType
  secret_label: string | null
  config_fields: string[]
  docs_url: string | null
}

export interface Connector {
  id: string
  workspace_id: string
  connector_type: string
  display_name: string
  name: string
  transport: string
  auth_type: string
  auth_scope: string
  status: ConnectorStatus
  has_auth: boolean
  config: Record<string, string | boolean>
  oauth_connected: boolean
  tools: string[]
  last_error: string | null
  last_tested_at: string | null
  created_at: string
  updated_at: string
}

// Never carries the ciphertext or the plaintext: the response model has no field for
// either, so a secret cannot leave the server through this client.
export interface ConnectorInput {
  connector_type: string
  name: string
  auth_secret: string
  config: Record<string, string | boolean>
  trust_server?: boolean
}

export async function listCatalog(workspaceId: string): Promise<CatalogEntry[]> {
  const response = await apiClient.get<{ entries: CatalogEntry[]; total: number }>(
    `/api/workspaces/${workspaceId}/connectors/catalog`
  )
  return response.data.entries
}

export async function listConnectors(
  workspaceId: string,
  usable = false
): Promise<Connector[]> {
  const response = await apiClient.get<{ connectors: Connector[]; total: number }>(
    `/api/workspaces/${workspaceId}/connectors`,
    { params: usable ? { usable: true } : undefined }
  )
  return response.data.connectors
}

export async function createConnector(
  workspaceId: string,
  data: ConnectorInput
): Promise<Connector> {
  const response = await apiClient.post<Connector>(
    `/api/workspaces/${workspaceId}/connectors`,
    data
  )
  return response.data
}

export async function updateConnector(
  workspaceId: string,
  connectorId: string,
  data: Omit<ConnectorInput, 'connector_type'>
): Promise<Connector> {
  const response = await apiClient.put<Connector>(
    `/api/workspaces/${workspaceId}/connectors/${connectorId}`,
    data
  )
  return response.data
}

export async function testConnector(workspaceId: string, connectorId: string): Promise<Connector> {
  const response = await apiClient.post<Connector>(
    `/api/workspaces/${workspaceId}/connectors/${connectorId}/test`
  )
  return response.data
}

export async function deleteConnector(workspaceId: string, connectorId: string): Promise<void> {
  await apiClient.delete(`/api/workspaces/${workspaceId}/connectors/${connectorId}`)
}


export async function* signInConnector(
  workspaceId: string, connectorId: string, signal: AbortSignal,
): AsyncGenerator<{ url?: string; connector?: Connector; error?: string }> {
  const response = await apiClient.post<ReadableStream<Uint8Array>>(
    `/api/workspaces/${workspaceId}/connectors/${connectorId}/oauth/start`,
    undefined,
    { adapter: 'fetch', responseType: 'stream', signal },
  )
  const reader = response.data.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) return
      pending += decoder.decode(value, { stream: true })
      const lines = pending.split('\n')
      pending = lines.pop() ?? ''
      for (const line of lines) {
        if (line) yield JSON.parse(line)
      }
    }
  } finally {
    await reader.cancel()
  }
}

export async function finishConnectorSignIn(
  workspaceId: string, callback: { state: string; code: string; error: boolean },
) {
  await apiClient.post(`/api/workspaces/${workspaceId}/connectors/oauth/callback`, callback)
}

export async function disconnectConnectorSignIn(workspaceId: string, connectorId: string) {
  const response = await apiClient.delete<{ revoked: boolean }>(
    `/api/workspaces/${workspaceId}/connectors/${connectorId}/oauth`,
  )
  return response.data
}
