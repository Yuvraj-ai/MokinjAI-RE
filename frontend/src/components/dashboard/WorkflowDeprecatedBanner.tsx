import { Callout } from '../ui/Feedback'

/** Shown on every legacy Workflows page. Workflows are kept for reference only. */
export default function WorkflowDeprecatedBanner({ className }: { className?: string }) {
  return (
    <Callout tone="warning" title="Workflows are deprecated and non-functional" className={className}>
      The visual workflow canvas is a legacy feature. Running a workflow is disabled and no new workflows can be
      created. Build an agent instead and call it from your app through the API.
    </Callout>
  )
}
