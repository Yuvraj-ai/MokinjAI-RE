import type { AgentFiles } from '../../api/agents'
import { filesPayload, readFiles } from '../../lib/agentFiles'
import { Switch } from '../ui/Controls'

interface AgentFileSwitchesProps {
  value: AgentFiles | null
  onChange: (next: AgentFiles | null) => void
  error?: string
}

type SwitchKey = 'image' | 'document_upload' | 'document_output'

const ROWS: { key: SwitchKey; label: string; hint: string }[] = [
  { key: 'image', label: 'Image upload', hint: 'Users can attach images to a message.' },
  {
    key: 'document_upload',
    label: 'Document upload',
    hint: 'Users can attach DOCX, XLSX, PPTX, PDF, CSV, TXT and MD files to a message.',
  },
  {
    key: 'document_output',
    label: 'Document output',
    hint: 'The agent can create and edit files and give download links. Files are kept for 30 days.',
  },
]

/** The three file switches of an agent. They say nothing about the selected model. */
export default function AgentFileSwitches({ value, onChange, error }: AgentFileSwitchesProps) {
  const files = readFiles(value)

  const isOn = (key: SwitchKey) =>
    key === 'image' ? files.media_upload.includes('image') : files[key]

  const toggle = (key: SwitchKey, next: boolean) => {
    const updated: AgentFiles =
      key === 'image'
        ? { ...files, media_upload: next ? ['image'] : [] }
        : { ...files, [key]: next }
    onChange(filesPayload(updated))
  }

  return (
    <div className="space-y-3">
      {ROWS.map((row) => (
        <div key={row.key} className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <span className="block text-[13px] text-ink">{row.label}</span>
            <span className="block text-[10.5px] text-ink-subtle">{row.hint}</span>
          </div>
          <Switch label={row.label} checked={isOn(row.key)} onChange={(next) => toggle(row.key, next)} />
        </div>
      ))}
      {error && <span className="mt-1 block text-xs text-status-error">{error}</span>}
    </div>
  )
}
