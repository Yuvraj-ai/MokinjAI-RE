import { useState } from 'react'
import { Compass } from 'lucide-react'
import apiClient, { axiosDetail } from '../api/client'
import type { TokenResponse, User } from '../types/auth'
import Button from '../components/ui/Button'
import { useDemo } from '../components/demo/DemoAccess'
import { Link, Navigate } from 'react-router-dom'
import { useAuthStore } from '../store/authStore'
import LoginForm from '../components/auth/LoginForm'
import AdminOTPLogin from '../components/auth/AdminOTPLogin'

export default function LoginPage({ demoEntry = false }: { demoEntry?: boolean }) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)

  const demo = useDemo()
  const login = useAuthStore((s) => s.login)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function enterDemo() {
    setBusy(true)
    setError(null)
    try {
      const { data } = await apiClient.post<TokenResponse & { user: User }>('/api/auth/demo')
      login(data.user, data.access_token, data.refresh_token)
    } catch (caught) {
      setError(axiosDetail(caught) ?? 'Could not open the demo. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  if (isAuthenticated && (!demoEntry || demo)) {
    return <Navigate to={demo ? '/agents' : '/dashboard'} replace />
  }

  return (
    <div className="min-h-screen bg-canvas flex flex-col lg:flex-row">
      {/* Left: brand panel framed in a window with small, clean borders */}
      <div className="hidden lg:flex lg:w-1/2 p-3 sm:p-4 lg:p-5">
        <div className="w-full h-full relative bg-[#262334] border border-line/40 dark:border-white/10 rounded-3xl flex flex-col justify-end p-8 xl:p-12 overflow-hidden shadow-sm">
          {/* Mokinjay Dither Illustration zoomed to frame, positioned top so moon and bird are not cut */}
          <div className="absolute inset-0 select-none pointer-events-none">
            <img
              src="/ditther-1794604960622.png"
              alt="Mokinjay Illustration"
              className="w-full h-full object-cover object-top"
            />
          </div>

          {/* Text moved to bottom left */}
          <div className="relative z-10 flex flex-col justify-end pt-2">
            <p className="text-[#A8A49C] text-xs font-mono tracking-[0.25em] uppercase mb-3 animate-fade-in">
              Intelligent Automation
            </p>
            <h1 className="text-4xl xl:text-5xl font-semibold text-[#FFFFFF] leading-[1.05] tracking-tight mb-4 animate-fade-in-up stagger-1">
              Mokinjay
            </h1>
            <div className="h-px w-20 bg-[#FFFFFF]/20 mb-4 animate-fade-in-up stagger-2" />
            <p className="text-[#FFFFFF]/70 text-sm xl:text-base max-w-md leading-relaxed mb-6 animate-fade-in-up stagger-3">
              Build, orchestrate, and deploy AI agents with surgical precision.
              A workspace designed for builders who value clarity.
            </p>
            <div className="flex items-center gap-3 animate-fade-in-up stagger-4">
              <span className="font-mono text-xs uppercase tracking-widest text-[#FFFFFF]/50">
                Agent Builder
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Right: Login form */}
      <div className="flex-1 flex items-center justify-center px-6 py-12 lg:px-16">
        <div className="w-full max-w-md animate-fade-in">
          {/* Mobile-only brand */}
          <div className="lg:hidden mb-10 text-center">
            <div className="mx-auto mb-4 w-10 h-10 bg-[#141414] rounded-lg flex items-center justify-center">
              <svg viewBox="0 0 24 24" className="w-5 h-5 text-[#FFFFFF]" fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
                <path d="M12 2L7 8h3v6h4V8h3l-5-6z" />
              </svg>
            </div>
            <h1 className="text-2xl font-semibold text-ink tracking-tight">Mokinjay</h1>
            <p className="mt-1 font-mono text-[11px] uppercase tracking-widest text-ink-subtle">
              Agent Builder
            </p>
          </div>

          <div className="bg-surface border border-line rounded-2xl px-8 py-9">
            {demoEntry ? (
              <div className="space-y-5">
                <div className="inline-flex rounded-xl border border-line bg-surface-muted p-2.5">
                  <Compass className="h-5 w-5 text-ink" aria-hidden />
                </div>
                <div>
                  <h2 className="text-2xl font-semibold tracking-tight text-ink">Try Mokinjay</h2>
                  <p className="mt-2 text-sm leading-relaxed text-ink-muted">
                    Explore the example agents, inspect their settings, and open recorded
                    Playground runs in a private demo workspace. No account required.
                  </p>
                </div>
                <p className="rounded-lg border border-line bg-surface-muted p-3 text-xs leading-relaxed text-ink-muted">
                  The read-only workspace and its recorded examples reset five hours after you enter.
                  Live chat requires signing in.
                  {isAuthenticated && ' Entering the demo switches this browser to the guest workspace.'}
                </p>
                {error && <p role="alert" className="text-sm text-status-error">{error}</p>}
                <Button className="w-full" onClick={() => void enterDemo()} loading={busy}>Enter Demo Mode</Button>
                <Link to="/login" className="block text-center text-xs text-ink-muted hover:text-ink">Back to sign in</Link>
              </div>
            ) : (
              <>
                <LoginForm />
                <AdminOTPLogin />
                <Link to="/demo" className="mt-5 block text-center text-sm font-medium text-ink-muted hover:text-ink">
                  Enter Demo Mode
                </Link>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
