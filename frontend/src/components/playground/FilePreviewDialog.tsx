import { useState } from 'react'
import { Check, Download, LibraryBig } from 'lucide-react'
import {
  chatFileProblem,
  downloadChatFile,
  saveToLibrary,
  type ChatFile,
  type ChatFileProblem,
} from '../../api/chatFiles'
import type { FileItem } from '../../api/files'
import { canSaveToLibrary, expiryLabel, formatBytes } from '../../lib/filePreview'
import { toast } from '../../lib/toast'
import Button from '../ui/Button'
import Modal from '../ui/Modal'
import ImageViewer from './preview/ImageViewer'
import PdfViewer from './preview/PdfViewer'
import ProblemNotice from './preview/ProblemNotice'
import TableViewer from './preview/TableViewer'
import TextViewer from './preview/TextViewer'

interface FilePreviewDialogProps {
  workspaceId: string
  file: ChatFile | null
  /** Editors and above; viewers never see Save to library. */
  canSave: boolean
  onClose: () => void
  onSaved?: (item: FileItem) => void
}

const SAVE_ERRORS: Partial<Record<ChatFileProblem, string>> = {
  name_taken: 'A library file with this name already exists',
  type_not_allowed: 'This file type cannot be saved to the library',
  gone: 'This file is no longer available',
}

export default function FilePreviewDialog(props: FilePreviewDialogProps) {
  // Keyed by file id: a different file gets fresh viewer, retry and problem state.
  return props.file ? <Dialog key={props.file.id} {...props} file={props.file} /> : null
}

function Dialog({
  workspaceId,
  file,
  canSave,
  onClose,
  onSaved,
}: FilePreviewDialogProps & { file: ChatFile }) {
  const [problem, setProblem] = useState<ChatFileProblem | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const gone = file.status !== 'active' || problem === 'gone'

  async function download() {
    try {
      await downloadChatFile(workspaceId, file)
    } catch (error) {
      toast.error(SAVE_ERRORS[chatFileProblem(error)] ?? 'Could not download the file')
    }
  }

  async function save() {
    setSaving(true)
    try {
      const item = await saveToLibrary(workspaceId, file.id)
      setSaved(true)
      toast.success('Saved to library', item.filename ?? undefined)
      onSaved?.(item)
    } catch (error) {
      toast.error(SAVE_ERRORS[chatFileProblem(error)] ?? 'Could not save the file')
    } finally {
      setSaving(false)
    }
  }

  const footer = (
    <>
      {!gone && (
        <Button variant="secondary" onClick={download}>
          <Download className="h-4 w-4" />
          Download
        </Button>
      )}
      {!gone && canSave && canSaveToLibrary(file.mime_type) && (
        <Button variant="secondary" onClick={save} loading={saving} disabled={saved}>
          {saved ? <Check className="h-4 w-4" /> : <LibraryBig className="h-4 w-4" />}
          {saved ? 'Saved to library' : 'Save to library'}
        </Button>
      )}
      <Button onClick={onClose}>Close</Button>
    </>
  )

  return (
    <Modal
      open
      onClose={onClose}
      title={file.filename}
      description={`${formatBytes(file.size)} · ${expiryLabel(file)}`}
      width="xl"
      footer={footer}
    >
      <Body workspaceId={workspaceId} file={file} gone={gone} onProblem={setProblem} />
    </Modal>
  )
}

function Body({
  workspaceId,
  file,
  gone,
  onProblem,
}: {
  workspaceId: string
  file: ChatFile
  gone: boolean
  onProblem: (problem: ChatFileProblem) => void
}) {
  if (gone) return <ProblemNotice problem="gone" />
  const viewer = { workspaceId, file, onProblem }
  switch (file.previewable) {
    case 'image':
      return <ImageViewer {...viewer} />
    case 'pdf':
      return <PdfViewer {...viewer} />
    case 'text':
      return <TextViewer {...viewer} />
    case 'table':
      return <TableViewer {...viewer} />
    default:
      return <ProblemNotice problem="no_preview" />
  }
}
