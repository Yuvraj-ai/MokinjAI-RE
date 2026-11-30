import type { AgentFiles } from '../api/agents'

export const NO_FILES: AgentFiles = {
  media_upload: [],
  document_upload: false,
  document_output: false,
}

/** The three switches as the dialog edits them: `null` and partial values read as off. */
export function readFiles(value: AgentFiles | null | undefined): AgentFiles {
  return {
    media_upload: [...(value?.media_upload ?? [])],
    document_upload: value?.document_upload ?? false,
    document_output: value?.document_output ?? false,
  }
}

/** What the form sends: `null` when all three are off (the server stores NULL then). */
export function filesPayload(value: AgentFiles | null): AgentFiles | null {
  const files = readFiles(value)
  const allOff =
    files.media_upload.length === 0 && !files.document_upload && !files.document_output
  return allOff ? null : files
}
