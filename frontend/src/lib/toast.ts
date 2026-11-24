/* Adapted from Bencho Toast stack (MIT, bencho.dev/licence).
   App-wide toast store: a module-level queue any code can push to, read in
   React with useToasts(). Newest first. Each toast dismisses itself after a
   time set by its kind; the timers stop while the stack is open (hover or
   focus) and carry on with the time they had left when it closes. */
import { useSyncExternalStore } from 'react'

export type ToastKind = 'success' | 'info' | 'error' | 'warning'
export type Toast = { id: number; kind: ToastKind; title: string; body?: string; createdAt: number }

const DURATION: Record<ToastKind, number> = { success: 5000, info: 5000, warning: 8000, error: 10000 }
const MAX_QUEUE = 20

type Timer = { handle: ReturnType<typeof setTimeout> | null; remaining: number; startedAt: number }

let toasts: Toast[] = []
let nextId = 1
let paused = false
const timers = new Map<number, Timer>()
const listeners = new Set<() => void>()

function emit() {
  listeners.forEach((l) => l())
}

function startTimer(id: number) {
  const t = timers.get(id)
  if (!t || t.handle !== null) return
  t.startedAt = Date.now()
  t.handle = setTimeout(() => dismiss(id), t.remaining)
}

function stopTimer(id: number) {
  const t = timers.get(id)
  if (!t || t.handle === null) return
  clearTimeout(t.handle)
  t.handle = null
  t.remaining = Math.max(0, t.remaining - (Date.now() - t.startedAt))
}

function forget(id: number) {
  const t = timers.get(id)
  if (t?.handle != null) clearTimeout(t.handle)
  timers.delete(id)
}

function push(kind: ToastKind, title: string, body?: string): number {
  const id = nextId++
  const next = [{ id, kind, title, body, createdAt: Date.now() }, ...toasts]
  const dropped = next.slice(MAX_QUEUE)
  toasts = next.slice(0, MAX_QUEUE)
  dropped.forEach((d) => forget(d.id))
  timers.set(id, { handle: null, remaining: DURATION[kind], startedAt: 0 })
  if (!paused) startTimer(id)
  emit()
  return id
}

function dismiss(id: number): void {
  if (!toasts.some((t) => t.id === id)) return
  forget(id)
  toasts = toasts.filter((t) => t.id !== id)
  emit()
}

export const toast = {
  success: (title: string, body?: string) => push('success', title, body),
  error: (title: string, body?: string) => push('error', title, body),
  info: (title: string, body?: string) => push('info', title, body),
  warning: (title: string, body?: string) => push('warning', title, body),
  dismiss,
}

export function pauseTimers(): void {
  paused = true
  timers.forEach((_, id) => stopTimer(id))
}

export function resumeTimers(): void {
  paused = false
  timers.forEach((_, id) => startTimer(id))
}

/** Empties the queue. Used by tests; the app has no "clear all". */
export function clearToasts(): void {
  timers.forEach((_, id) => forget(id))
  toasts = []
  emit()
}

export function getToasts(): Toast[] {
  return toasts
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useToasts(): Toast[] {
  return useSyncExternalStore(subscribe, getToasts, getToasts)
}
