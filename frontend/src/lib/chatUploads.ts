import type { AgentCapabilities, AgentFiles } from '../api/agents'
import { axiosDetail } from '../api/client'

/**
 * Upload rules for the Playground message box. The limits mirror the server for
 * convenience only: the server decides, and its codes map to the sentences below.
 */
export const LIMITS = {
  imagesPerMessage: 10,
  documentsPerMessage: 10,
  imageBytes: 10 * 1024 * 1024,
  ooxmlBytes: 20 * 1024 * 1024,
  pdfBytes: 50 * 1024 * 1024,
  textBytes: 10 * 1024 * 1024,
} as const

export type UploadKind = 'image' | 'document'

export const ATTACHMENT_NOT_FOUND = 'attachment_not_found'

const IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'webp', 'gif']
const OOXML_EXTENSIONS = ['docx', 'xlsx', 'pptx']
const DOCUMENT_EXTENSIONS = [...OOXML_EXTENSIONS, 'pdf', 'csv', 'txt', 'md']
const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']

/** For the file input: only types the server takes. */
export const ACCEPT_IMAGES = IMAGE_TYPES.join(',')
export const ACCEPT_DOCUMENTS = DOCUMENT_EXTENSIONS.map((ext) => `.${ext}`).join(',')
export const ACCEPT = `${ACCEPT_IMAGES},${ACCEPT_DOCUMENTS}`

export const UNSUPPORTED_TYPE =
  'Not supported. Use an image, PDF, Word, Excel, PowerPoint, CSV, text or Markdown file.'
export const SWITCHES_OFF = "Turn on Image upload or Document upload in the agent's Files settings."
export const IMAGE_SWITCH_OFF = "Turn on Image upload in the agent's Files settings."
export const DOCUMENT_SWITCH_OFF = "Turn on Document upload in the agent's Files settings."
export const MODEL_NO_IMAGES = 'This model cannot read images.'
const MODEL_NO_IMAGES_DOCS_OK = `${MODEL_NO_IMAGES} You can still attach documents.`
export const VIEWER_NO_FILES = 'Viewers cannot attach files.'

export interface PendingAttachment {
  key: string
  file: File
  kind: UploadKind
  status: 'uploading' | 'ready' | 'error'
  chatFile?: import('../api/chatFiles').ChatFile
  previewUrl?: string
  error?: string
}

function extensionOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot === -1 ? '' : name.slice(dot + 1).toLowerCase()
}

/** What kind of file this is, by its type and then its extension; `null` when unsupported. */
export function classifyFile(file: File): UploadKind | null {
  if (IMAGE_TYPES.includes(file.type)) return 'image'
  const ext = extensionOf(file.name)
  if (IMAGE_EXTENSIONS.includes(ext)) return 'image'
  if (DOCUMENT_EXTENSIONS.includes(ext)) return 'document'
  return null
}

export function documentLimit(file: File): number {
  const ext = extensionOf(file.name)
  if (OOXML_EXTENSIONS.includes(ext)) return LIMITS.ooxmlBytes
  if (ext === 'pdf' || file.type === 'application/pdf') return LIMITS.pdfBytes
  return LIMITS.textBytes
}

export interface UploadAllowance {
  image: boolean
  document: boolean
  /** Why attaching is off as a whole (neither kind allowed); null when something is allowed. */
  reason: string | null
  /** Why this one kind is not allowed; null when it is. */
  imageReason: string | null
  documentReason: string | null
}

export function uploadAllowance(
  files: AgentFiles | null,
  capabilities: AgentCapabilities | null,
  readOnly: boolean
): UploadAllowance {
  if (readOnly) {
    return {
      image: false,
      document: false,
      reason: VIEWER_NO_FILES,
      imageReason: VIEWER_NO_FILES,
      documentReason: VIEWER_NO_FILES,
    }
  }
  const imageSwitch = !!files?.media_upload?.includes('image')
  const modelImage = !!capabilities?.input_modalities?.includes('image')
  const image = imageSwitch && modelImage
  const document = !!files?.document_upload
  const imageReason = image
    ? null
    : !imageSwitch
      ? IMAGE_SWITCH_OFF
      : document
        ? MODEL_NO_IMAGES_DOCS_OK
        : MODEL_NO_IMAGES
  const documentReason = document ? null : DOCUMENT_SWITCH_OFF
  let reason: string | null = null
  if (!image && !document) reason = !imageSwitch ? SWITCHES_OFF : MODEL_NO_IMAGES
  return { image, document, reason, imageReason, documentReason }
}

const mb = (bytes: number) => Math.round(bytes / (1024 * 1024))

/** A message when the file cannot be added to what is already pending; otherwise null. */
export function checkNewFile(file: File, pending: PendingAttachment[]): string | null {
  const kind = classifyFile(file)
  if (kind === null) return UNSUPPORTED_TYPE
  const counted = pending.filter((item) => item.kind === kind && item.status !== 'error').length
  if (kind === 'image') {
    if (counted >= LIMITS.imagesPerMessage)
      return `You can attach up to ${LIMITS.imagesPerMessage} images per message.`
    if (file.size > LIMITS.imageBytes) return `This image is larger than ${mb(LIMITS.imageBytes)} MB.`
    return null
  }
  if (counted >= LIMITS.documentsPerMessage)
    return `You can attach up to ${LIMITS.documentsPerMessage} documents per message.`
  const limit = documentLimit(file)
  if (file.size > limit) return `This document is larger than ${mb(limit)} MB.`
  return null
}

const PROBLEMS: Record<string, string> = {
  image_rejected: 'This image could not be processed.',
  image_type_not_supported: 'Only PNG, JPEG, WebP and GIF images are accepted.',
  file_too_large: 'This file is larger than the allowed size.',
  too_many_attachments: `You can attach up to ${LIMITS.imagesPerMessage} images and ${LIMITS.documentsPerMessage} documents per message.`,
  media_upload_off: "Image upload is turned off in this agent's Files settings.",
  media_type_not_supported: MODEL_NO_IMAGES,
  document_upload_off: "Document upload is turned off in this agent's Files settings.",
  type_mismatch: 'The content of this file does not match its type.',
  type_not_allowed: UNSUPPORTED_TYPE,
  encrypted_file: 'Encrypted or password-protected files cannot be read.',
  [ATTACHMENT_NOT_FOUND]: 'Those attachments are no longer available. Attach them again.',
}

/** The server code an upload or send error stands for, or null. */
export function problemCode(error: unknown): string | null {
  const detail = axiosDetail(error)
  if (detail) return detail
  if (error instanceof Error && error.message) return error.message
  return null
}

/** A human sentence for a known server code; null for anything else. */
export function knownProblem(error: unknown): string | null {
  const code = problemCode(error)
  if (!code) return null
  if (PROBLEMS[code]) return PROBLEMS[code]
  if (code.startsWith('invalid_file')) return 'This file is not valid or is damaged.'
  return null
}

export function uploadProblemMessage(error: unknown): string {
  return knownProblem(error) ?? 'The file could not be uploaded.'
}
