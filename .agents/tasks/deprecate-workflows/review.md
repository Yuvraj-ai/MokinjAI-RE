# Mark legacy Workflows as deprecated and non-functional

The change adds a Deprecated badge to the sidebar Workflows item and a shared warning banner (`WorkflowDeprecatedBanner`, built on the existing `Callout`) to `/workflows` and `/workflows/:id/edit`. The New Workflow button and the canvas Run button are disabled. Steering files (product, project-status, structure) now say Workflows is deprecated and non-functional. No code is deleted and the canvas is not renamed. Two commits: frontend, then docs.

Watch for: the editor still allows editing and saving a workflow (possible, minor, matches "mark, don't delete"). Lint reports 40 problems, recorded as identical before and after.

**Verdict**: APPROVED

## High-level view

The sidebar gets a badge, with a "(deprecated)" tooltip when collapsed. Both pages share one banner component. Disabling is done with a constant flag in `CanvasToolbar` and `disabled` on the New Workflow button, so re-enabling is a one-line revert.

The steering edits are state-only, with no dates or hashes. They match the code: badge, banner, disabled buttons, code kept in place.

<details>
<summary>Issues (2)</summary>

1. **Editor save/edit still active** (possible, non-blocking) — only Run is disabled in the editor. The task asks for marking, so this is acceptable. Disable save too if the owner wants a stricter read.
2. **Lint baseline** (confirmed from commit message, non-blocking) — 40 pre-existing lint problems, same set before and after. No action for this change.

</details>

<details>
<summary>Details</summary>

### Disable mechanism
`WORKFLOW_RUN_DISABLED` guards both the button state and the handler body in `CanvasToolbar`, so a keyboard or programmatic trigger also no-ops. The Dashboard "New Workflow" button is `disabled`, so `handleCreateWorkflow` cannot fire from the UI. The handler and the `createWorkflow` import stay, consistent with the no-deletion rule.

### Scope and conventions
The diff touches only Sidebar, the two workflow pages, the canvas toolbar, the new banner and three steering files. It uses the existing `Badge` and `Callout` primitives. The commit messages record build OK, 134/134 tests and an unchanged lint baseline. The docs commit is docs only. Nothing indicates a push or a merge into main. The `/workflows` page copy was also changed from "Build and manage..." to "Legacy workflow canvas, kept for reference only", which is within scope.

</details>

<details>
<summary>File map</summary>

- `.kiro/steering/{product,project-status,structure}.md`: deprecation state
- `components/dashboard/WorkflowDeprecatedBanner.tsx`: new shared banner
- `components/flow/toolbar/CanvasToolbar.tsx`: Run disabled
- `components/layout/Sidebar.tsx`: Deprecated badge and tooltip
- `pages/DashboardPage.tsx`: badge, banner, New Workflow disabled
- `pages/WorkflowEditorPage.tsx`: banner

Full diff: `git diff 286883e...HEAD` in the deprecate-workflows worktree.

</details>
