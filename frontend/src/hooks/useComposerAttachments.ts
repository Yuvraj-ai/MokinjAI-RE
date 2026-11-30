import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { deleteChatFile, uploadChatFile } from '../api/chatFiles'
import {
  checkNewFile,
  classifyFile,
  uploadProblemMessage,
  type PendingAttachment,
} from '../lib/chatUploads'

export interface ComposerAttachments {
  items: PendingAttachment[]
  /** Validate and queue files; uploads run one at a time, in the order given. */
  add: (files: File[]) => void
  /** Remove one item; an uploaded file is deleted on the server too. */
  remove: (key: string) => Promise<void>
  /** Empty the strip without deleting anything (after a send, or a session switch). */
  clear: () => void
  /** Ids of the uploaded files, in selection order. */
  ids: string[]
  /** True while any upload is still running or waiting. */
  busy: boolean
}

let counter = 0
const NONE: PendingAttachment[] = []

function revoke(item: PendingAttachment) {
  if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
}

/**
 * The files chosen for the next message. Each is uploaded as soon as it is added, strictly
 * one after another: ten pasted images must not start ten image workers on the server,
 * and the order the user chose is the order the model sees.
 */
export function useComposerAttachments(
  workspaceId: string | null,
  sessionId: string | null
): ComposerAttachments {
  // The strip belongs to one session: items stored for another are never shown.
  const [store, setStore] = useState<{ sessionId: string | null; items: PendingAttachment[] }>({
    sessionId,
    items: [],
  })
  const items = store.sessionId === sessionId ? store.items : NONE
  const itemsRef = useRef<PendingAttachment[]>([])
  const sessionRef = useRef<string | null>(sessionId)
  const queueRef = useRef<Promise<void>>(Promise.resolve())
  const cancelledRef = useRef<Set<string>>(new Set())
  // Bumped whenever the strip is emptied for another session, so a late upload result
  // from the previous one is dropped instead of appearing in the new strip.
  const generationRef = useRef(0)

  const commit = useCallback((next: PendingAttachment[]) => {
    itemsRef.current = next
    setStore({ sessionId: sessionRef.current, items: next })
  }, [])

  const patch = useCallback(
    (key: string, changes: Partial<PendingAttachment>) => {
      commit(itemsRef.current.map((item) => (item.key === key ? { ...item, ...changes } : item)))
    },
    [commit]
  )

  const reset = useCallback(() => {
    itemsRef.current.forEach(revoke)
    cancelledRef.current.clear()
    generationRef.current += 1
    commit([])
  }, [commit])

  // Leaving a session (or the page) frees its previews; the uploads stay until they expire.
  useEffect(() => {
    sessionRef.current = sessionId
    const cancelled = cancelledRef.current
    return () => {
      itemsRef.current.forEach(revoke)
      itemsRef.current = []
      cancelled.clear()
      generationRef.current += 1
    }
  }, [sessionId])

  const upload = useCallback(
    async (key: string, file: File, generation: number) => {
      if (!workspaceId || !sessionId || cancelledRef.current.has(key)) return
      try {
        const chatFile = await uploadChatFile(workspaceId, sessionId, file)
        if (generation !== generationRef.current) return
        if (cancelledRef.current.has(key)) {
          await deleteChatFile(workspaceId, chatFile.id).catch(() => undefined)
          return
        }
        patch(key, { status: 'ready', chatFile })
      } catch (caught) {
        if (generation !== generationRef.current) return
        patch(key, { status: 'error', error: uploadProblemMessage(caught) })
      }
    },
    [workspaceId, sessionId, patch]
  )

  const add = useCallback(
    (files: File[]) => {
      if (!workspaceId || !sessionId) return
      const generation = generationRef.current
      const added: PendingAttachment[] = []
      for (const file of files) {
        const kind = classifyFile(file)
        const problem = checkNewFile(file, [...itemsRef.current, ...added])
        counter += 1
        const key = `attachment-${counter}`
        if (kind === null || problem) {
          added.push({ key, file, kind: kind ?? 'document', status: 'error', error: problem ?? undefined })
          continue
        }
        added.push({
          key,
          file,
          kind,
          status: 'uploading',
          previewUrl: kind === 'image' ? URL.createObjectURL(file) : undefined,
        })
      }
      commit([...itemsRef.current, ...added])
      for (const item of added) {
        if (item.status !== 'uploading') continue
        queueRef.current = queueRef.current.then(() => upload(item.key, item.file, generation))
      }
    },
    [workspaceId, sessionId, commit, upload]
  )

  const remove = useCallback(
    async (key: string) => {
      const item = itemsRef.current.find((candidate) => candidate.key === key)
      if (!item) return
      revoke(item)
      commit(itemsRef.current.filter((candidate) => candidate.key !== key))
      if (item.status === 'uploading') {
        cancelledRef.current.add(key)
      } else if (item.status === 'ready' && item.chatFile && workspaceId) {
        await deleteChatFile(workspaceId, item.chatFile.id).catch(() => undefined)
      }
    },
    [commit, workspaceId]
  )

  const ids = useMemo(
    () =>
      items.flatMap((item) => (item.status === 'ready' && item.chatFile ? [item.chatFile.id] : [])),
    [items]
  )
  const busy = items.some((item) => item.status === 'uploading')

  return { items, add, remove, clear: reset, ids, busy }
}
