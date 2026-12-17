import { useState } from 'react'
import { CircleHelp, Compass, LockKeyhole, Timer } from 'lucide-react'
import { useLocation } from 'react-router-dom'
import { useDemo } from './DemoAccess'
import Button from '../ui/Button'
import Modal from '../ui/Modal'

const pages: Record<string, [string, string, string, string]> = {
  agents: [
    'Explore the example agents',
    'An agent combines a model, instructions, and the tools it needs to do a job.',
    'Open Research Brief to see how it delegates to Document Analyst. The Playground shows recorded runs for both.',
    'The agents and their settings are read-only in this demo. Creating, editing or deleting agents requires signing in.',
  ],
  playground: [
    'Explore recorded Playground runs',
    'The Playground shows replies, reasoning, activity cards and the files each run used.',
    'Pick “Compare April and May sales” or “Summarize the operations notes” to inspect the recorded answer and steps.',
    'Recorded examples are read-only. Live chat, Quick Answers and OpenUI repair require signing in and your own model connection.',
  ],
  dashboard: [
    'Monitor example activity',
    'The dashboard summarizes the recorded demo runs, including requests, response times and token use.',
    'Open the recorded runs, then return here to inspect their summary and model breakdown.',
    'The workspace starts with two recorded example runs and resets with the demo.',
  ],
  logs: [
    'Inspect a recorded run',
    'Activity Logs show how each run ended, how long it took, and the details available for that run.',
    'Open either recorded example to inspect its prompt, answer, activity and model details.',
    'Recorded runs are labelled; only runs from this demo workspace are visible.',
  ],
  prompts: [
    'Read reusable system prompts',
    'System prompts define what an agent should do and how it should respond.',
    'Open Research Brief or Document Analyst to read the instructions behind each recorded example.',
    'The example prompts are read-only in this demo. Creating or editing prompts requires signing in.',
  ],
  'structured-outputs': [
    'Inspect reply shapes',
    'Structured outputs define the fields an integration can expect from a model response.',
    'Open ResearchBrief or DocumentReview to inspect its fields and compiled schema.',
    'The example schemas are read-only in this demo. Creating or editing them requires signing in.',
  ],
  files: [
    'Explore the sample file library',
    'The library contains two PDFs, two Word documents, and two Excel workbooks with fictional April and May sales data.',
    'Download a sample to inspect it, or open the recorded Playground runs that cite them.',
    'Uploads, folder changes and cloud imports require signing in. The sample files can be downloaded here.',
  ],
  'data-sources': [
    'Inspect database connections',
    'Data Sources is where database connections an agent can query are stored.',
    'Read how PostgreSQL, MySQL and MongoDB connections are configured.',
    'Saving connections, checking schemas and querying databases require signing in and are disabled in this demo.',
  ],
  skills: [
    'Read reusable instructions',
    'Skills describe repeatable tasks. A skill can refer to another skill or point the agent to a tool.',
    'Open Evidence Check or Review Workbook to read the instruction packs used by the example agents.',
    'The examples are read-only in this demo. Adding or editing skills requires signing in.',
  ],
  models: [
    'Inspect the recorded model setup',
    'A provider connection groups its models; each example agent points to one display-only model.',
    'Open either connection to inspect the model limits and capabilities used by the recorded runs.',
    'The connections are display-only and hold no API key. Adding, testing or syncing connections requires signing in.',
  ],
  tools: [
    'Read agent tools',
    'Tools give agents capabilities beyond text generation, such as running calculations.',
    'Inspect Percentage Change to see the Python tool used by Document Analyst.',
    'The example is read-only. Creating, editing or validating tools requires signing in.',
  ],
  connectors: [
    'Browse connectors',
    'Connectors let agents use external tools through a service you authorize.',
    'Read the predefined catalog and how custom HTTPS MCP servers are configured.',
    'Adding, testing or connecting MCP servers and starting OAuth require signing in and are disabled in this demo.',
  ],
  keys: [
    'Inspect an example API key',
    'API keys let external clients call selected agents with configured access and spending limits.',
    'Open Example integration to see its allowed agents, expiration, and sample budget.',
    'The example is disabled. Generating, editing, rotating or removing an API key requires signing in.',
  ],
}

export default function DemoGuide() {
  const demo = useDemo()
  const page = useLocation().pathname.split('/')[1]
  const [seen, setSeen] = useState(() => new Set<string>())
  const [reopened, setReopened] = useState<string | null>(null)
  const guide = pages[page]
  if (!demo?.demo_expires_at || !guide) return null

  const visit = `${demo.id}/${page}`
  const close = () => {
    setSeen((previous) => new Set(previous).add(visit))
    setReopened(null)
  }
  const [title, description, tryIt, limits] = guide

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2 text-xs text-ink-muted">
        <span className="flex items-center gap-2">
          <Compass className="h-4 w-4 text-ink" aria-hidden />
          <strong className="text-ink">Demo mode</strong>
          <span className="hidden sm:inline">· Read-only workspace · Recorded examples · Five-hour session</span>
        </span>
        <button onClick={() => setReopened(visit)} className="flex items-center gap-1.5 rounded-md px-2 py-1 hover:bg-surface-muted">
          <CircleHelp className="h-4 w-4" aria-hidden /> Page guide
        </button>
      </div>
      <Modal
        open={!seen.has(visit) || reopened === visit}
        onClose={close}
        title={title}
        description={description}
        footer={<Button onClick={close}>Explore this page</Button>}
      >
        <div className="space-y-3">
          <section className="flex gap-3 rounded-xl border border-line bg-surface-muted p-4">
            <Compass className="mt-0.5 h-4 w-4 shrink-0 text-ink" aria-hidden />
            <div>
              <h3 className="text-sm font-semibold text-ink">Try it</h3>
              <p className="mt-1 text-sm leading-relaxed text-ink-muted">{tryIt}</p>
            </div>
          </section>
          <section className="flex gap-3 rounded-xl border border-line p-4">
            <LockKeyhole className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" aria-hidden />
            <div>
              <h3 className="text-sm font-semibold text-ink">In this demo</h3>
              <p className="mt-1 text-sm leading-relaxed text-ink-muted">{limits}</p>
            </div>
          </section>
          <p className="flex items-center gap-2 px-1 pt-1 text-xs text-ink-subtle">
            <Timer className="h-4 w-4 shrink-0" aria-hidden />
            Demo data expires at {new Date(demo.demo_expires_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.
          </p>
        </div>
      </Modal>
    </>
  )
}
