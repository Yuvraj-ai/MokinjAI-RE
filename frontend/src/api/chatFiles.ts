import apiClient, { axiosDetail } from './client'
import type { FileItem } from './files'

/**
 * Chat files (uploads and files an agent generated): metadata, preview bytes,
 * download and Save to library. Every request goes through the authenticated
 * client; the browser is never navigated to an API URL.
 */

export type PreviewKind = 'image' | 'pdf' | 'text' | 'table'

export interface ChatFile {
  id: string
  filename: string
  mime_type: string
  size: number
  category: 'image' | 'document' | 'other'
  width: number | null
  height: number | null
  origin: 'chat_upload' | 'generated'
  created_at: string
  expires_at: string
  status: 'active' | 'expired' | 'deleted'
  previewable: PreviewKind | null
}

export interface TableSheet {
  name: string
  columns: string[]
  rows: string[][]
  truncated: boolean
}

export interface TablePreview {
  sheets: TableSheet[]
  note: string | null
}

export interface FetchedBlob {
  blob: Blob
  contentType: string
}

export type ChatFileProblem =
  | 'gone'
  | 'busy'
  | 'unreadable'
  | 'no_preview'
  | 'name_taken'
  | 'type_not_allowed'
  | 'failed'

const base = (workspaceId: string) => `/api/workspaces/${workspaceId}/chat-files`

export async function uploadChatFile(
  workspaceId: string,
  sessionId: string,
  file: File
): Promise<ChatFile> {
  const form = new FormData()
  form.append('file', file)
  const response = await apiClient.post<ChatFile>(
    `/api/workspaces/${workspaceId}/playground/sessions/${sessionId}/files`,
    form
  )
  return response.data
}

export async function getChatFile(workspaceId: string, fileId: string): Promise<ChatFile> {
  const response = await apiClient.get<ChatFile>(`${base(workspaceId)}/${fileId}`)
  return response.data
}

/** The media type of a Content-Type header: parameters dropped, lower-cased. */
function mediaType(header: unknown): string {
  if (typeof header !== 'string') return ''
  return header.split(';')[0].trim().toLowerCase()
}

export async function fetchPreviewBlob(
  workspaceId: string,
  fileId: string,
  signal?: AbortSignal
): Promise<FetchedBlob> {
  const response = await apiClient.get(`${base(workspaceId)}/${fileId}/preview`, {
    responseType: 'blob',
    signal,
  })
  const headers = response.headers as Record<string, unknown> | undefined
  return {
    blob: response.data as Blob,
    contentType: mediaType(headers?.['content-type']),
  }
}

export async function fetchTablePreview(
  workspaceId: string,
  fileId: string,
  signal?: AbortSignal
): Promise<TablePreview> {
  const response = await apiClient.get<TablePreview>(
    `${base(workspaceId)}/${fileId}/preview`,
    { signal }
  )
  return response.data
}

export async function downloadChatFile(
  workspaceId: string,
  file: Pick<ChatFile, 'id' | 'filename'>
): Promise<void> {
  // Fetched through the authenticated client because the endpoint needs the bearer token.
  const response = await apiClient.get(`${base(workspaceId)}/${file.id}/download`, {
    responseType: 'blob',
  })
  const url = URL.createObjectURL(response.data as Blob)
  const link = document.createElement('a')
  link.href = url
  link.download = file.filename
  link.click()
  URL.revokeObjectURL(url)
}

export async function saveToLibrary(
  workspaceId: string,
  fileId: string,
  body: { folder_id?: string; name?: string } = {}
): Promise<FileItem> {
  const response = await apiClient.post<FileItem>(
    `${base(workspaceId)}/${fileId}/save-to-library`,
    body
  )
  return response.data
}

export async function deleteChatFile(workspaceId: string, fileId: string): Promise<void> {
  await apiClient.delete(`${base(workspaceId)}/${fileId}`)
}

/** Which user-facing problem an error from the chat-file endpoints stands for. */
export function chatFileProblem(error: unknown): ChatFileProblem {
  const status = (error as { response?: { status?: number } } | null)?.response?.status
  const detail = axiosDetail(error)
  if (status === 410 || status === 404) return 'gone'
  if (status === 503) return 'busy'
  if (status === 422) return 'unreadable'
  if (status === 415) return 'no_preview'
  if (status === 409) return 'name_taken'
  if (status === 400 && detail === 'type_not_allowed_in_library') return 'type_not_allowed'
  return 'failed'
}
