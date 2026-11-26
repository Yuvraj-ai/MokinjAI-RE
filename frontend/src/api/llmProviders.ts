import apiClient from './client'
import type { LlmProvider } from './llmProfiles'

export type ProviderStatus = 'verified' | 'unconfirmed'

export type SourceName = 'openrouter' | 'google' | 'anthropic' | 'openai' | 'langchain'
export interface ModelSources {
  limits?: SourceName
  prices?: SourceName
}

export interface ProviderModel {
  id: string
  model_id: string
  name: string
  provider: LlmProvider
  context_window: number
  compaction_at_tokens: number
  max_output_tokens: number | null
  input_price_per_million: number
  output_price_per_million: number
  cache_price_per_million: number
  status: 'verified' | 'failed' | 'retired'
  last_error: string | null
  usable: boolean
  sources: ModelSources
  default_window: boolean
}

export interface Provider {
  id: string
  workspace_id: string
  name: string
  provider: LlmProvider
  base_url: string | null
  has_api_key: boolean
  status: ProviderStatus
  last_error: string | null
  created_at: string
  updated_at: string
  models: ProviderModel[]
}

export interface ModelInput {
  id?: string | null
  model_id: string
  name: string
  context_window?: number | null
  compaction_at_tokens?: number | null
  max_output_tokens?: number | null
  input_price_per_million: number
  output_price_per_million: number
  cache_price_per_million: number
  sources?: ModelSources
  default_window?: boolean
}

export interface ProviderTestInput {
  name: string
  provider: LlmProvider
  api_key: string
  base_url: string | null
  /** Omit for hosted providers to keep the stored models. */
  models?: ModelInput[]
  save_anyway: boolean
}

export type ConnectionField = 'api_key' | 'base_url' | 'connection'

export interface ProviderTestResponse {
  saved: boolean
  connection: { ok: boolean; field: ConnectionField | null; error: string | null }
  models: { index: number; id: string | null; model_id: string; ok: boolean; error: string | null }[]
  provider: Provider | null
  /** Model ids saved with the default context window. */
  defaulted?: string[]
}

export interface ProviderSyncResponse extends Provider {
  added: number
  retired: number
}

const base = (workspaceId: string) => `/api/workspaces/${workspaceId}/llm-providers`

export async function listProviders(workspaceId: string): Promise<Provider[]> {
  const response = await apiClient.get<{ providers: Provider[]; total: number }>(base(workspaceId))
  return response.data.providers
}

/** Tests a connection and its models; saves it when every model passes (or save_anyway is set). */
export async function testProvider(
  workspaceId: string,
  providerId: string | null,
  data: ProviderTestInput
): Promise<ProviderTestResponse> {
  const url = providerId ? `${base(workspaceId)}/${providerId}/test` : `${base(workspaceId)}/test`
  const response = await apiClient.post<ProviderTestResponse>(url, data)
  return response.data
}

export async function deleteProvider(workspaceId: string, providerId: string): Promise<void> {
  await apiClient.delete(`${base(workspaceId)}/${providerId}`)
}

export async function syncProvider(workspaceId: string, providerId: string): Promise<ProviderSyncResponse> {
  const response = await apiClient.post<ProviderSyncResponse>(`${base(workspaceId)}/${providerId}/sync`)
  return response.data
}
