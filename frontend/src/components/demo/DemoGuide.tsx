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
    'Try Quick Answers for a short reply when it’s available, or open Research Brief to see how it delegates to Document Analyst. Edit an agent’s prompt to see how its replies change.',
    'The agents’ models, tools, files, and other settings are available to view. Creating or deleting agents requires signing in.',
  ],
  playground: [
    'Run an agent in the Playground',
    'The Playground lets you talk to an agent and follow its replies and tool activity as they happen.',
    'Select Document Analyst and ask “Compare April and May revenue using the sample spreadsheets. Generate a downloadable Excel summary.”',
    'Each agent keeps its 10 newest sessions. Start a new one to remove the oldest. Your workspace includes 20 Playground requests.',
  ],
  dashboard: [
    'Monitor your agent runs',
    'The dashboard summarizes your own demo activity, including run counts, response times, and estimated cost.',
    'Run an agent in the Playground, then return here to inspect its activity.',
    'Your dashboard starts empty and resets with the workspace.',
  ],
  logs: [
    'Inspect an individual run',
    'Activity Logs show how an agent run ended, how long it took, and details available for that run.',
    'Run an agent in the Playground, then open its execution here. Use the filters to narrow the list.',
    'You only see runs from your demo workspace.',
  ],
  prompts: [
    'Write reusable system prompts',
    'System prompts define what an agent should do and how it should respond.',
    'Read the two examples, then create a prompt of your own. In an agent’s configuration, choose Insert from Prompts to copy it in.',
    'The two example prompts are read-only. The library holds up to 10 prompts in total.',
  ],
  'structured-outputs': [
    'Give replies a predictable shape',
    'Structured outputs define the fields an integration can expect in a model’s response.',
    'Open ResearchBrief or DocumentReview to inspect its fields. Create a schema from scratch or paste a JSON Schema.',
    'The two example schemas are read-only. The library holds up to 10 schemas in total.',
  ],
  files: [
    'Explore the sample file library',
    'The library contains two PDFs, two Word documents, and two Excel workbooks with fictional April and May sales data.',
    'Download a sample to inspect it, or ask Document Analyst about the files in the Playground.',
    'Library uploads and imports from OneDrive and Google Drive require signing in. You can still attach files to a Playground conversation.',
  ],
  'data-sources': [
    'Explore database connections',
    'Data Sources is where you configure external databases that agents can query.',
    'Open the connection form to see which settings are needed for PostgreSQL, MySQL, and MongoDB.',
    'You can save connection settings in this demo. Live database checks require signing in.',
  ],
  skills: [
    'Give agents reusable instructions',
    'Skills describe repeatable tasks. A skill can refer to another skill or point the agent to a tool.',
    'Read Evidence Check or Review Workbook, then create a short instruction pack of your own.',
    'You can add up to 10 skills. The examples and agent assignments are read-only.',
  ],
  models: [
    'Inspect model connections',
    'A provider connection groups its credentials and the models it makes available to agents.',
    'Open a starter connection to inspect its models. You can also add a connection using your own credentials and a supported hosted provider.',
    'The examples are read-only. The demo allows four connections in total.',
  ],
  tools: [
    'Explore tools agents can call',
    'Tools give agents capabilities beyond text generation, such as running calculations or working with files.',
    'Inspect Percentage Change or create a Python tool and validate its inputs.',
    'You can add up to 10 tools. The example and its agent assignment are read-only.',
  ],
  connectors: [
    'Try a connector or custom MCP server',
    'Connectors let agents use external tools through a service you authorize.',
    'Select a connector from the library or add your own public HTTPS MCP server. For MCP, enable Use in my chats to make it available in the Playground.',
    'Your connectors and stored credentials are cleared when your five-hour demo ends.',
  ],
  keys: [
    'Inspect an example API key',
    'API keys let external clients call selected agents with configured access and spending limits.',
    'Open Example integration to see its allowed agents, expiration, and sample budget.',
    'The example is disabled. Generating, editing, or removing an API key requires signing in.',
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
          <span className="hidden sm:inline">· Private guest workspace · Five-hour session</span>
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
