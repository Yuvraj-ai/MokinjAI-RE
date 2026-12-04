import { useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, ExternalLink, ShieldCheck } from 'lucide-react'
import {
  createConnector, signInConnector, testConnector, updateConnector, type Connector,
} from '../../api/connectors'
import { axiosDetail } from '../../api/client'
import Button from '../ui/Button'
import { Checkbox } from '../ui/Controls'
import { Input, Label, Select } from '../ui/Field'
import { Callout } from '../ui/Feedback'
import Modal from '../ui/Modal'

const endpoints = [
  ['issuer_url', 'Issuer URL'],
  ['metadata_url', 'Metadata URL'],
  ['authorization_url', 'Authorization URL'],
  ['token_url', 'Token URL'],
  ['revocation_url', 'Revocation URL'],
  ['registration_url', 'Registration URL'],
]

export default function CustomMCPDialog({ workspaceId, connector, onSave, onClose }: {
  workspaceId: string
  connector: Connector | null
  onSave: (connector: Connector) => void
  onClose: () => void
}) {
  const id = useId()
  const [saved, setSaved] = useState(connector)
  const [name, setName] = useState(connector?.name ?? '')
  const [settings, setSettings] = useState<Record<string, string | boolean>>(connector?.config ?? {
    auth_type: 'none', use_in_chats: false, oauth_client: 'automatic', api_key_header: 'Authorization',
  })
  const [secret, setSecret] = useState('')
  const [advanced, setAdvanced] = useState(false)
  const [trusted, setTrusted] = useState(false)
  const [busy, setBusy] = useState(false)
  const [authorization, setAuthorization] = useState('')
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  const authorizationLink = useRef<HTMLAnchorElement>(null)

  useEffect(() => () => request.current?.abort(), [])
  useEffect(() => {
    if (authorization) authorizationLink.current?.focus()
  }, [authorization])

  const value = (key: string) => String(settings[key] ?? '')
  const change = (key: string, next: string | boolean) => {
    setSettings((previous) => ({ ...previous, [key]: next }))
    if (key !== 'description' && key !== 'use_in_chats') setTrusted(false)
  }
  const oauth = value('auth_type') === 'oauth'
  const apiKey = value('auth_type') === 'api_key'
  const manual = oauth && value('oauth_client') === 'manual'
  const clientAuth = value('client_auth_method') || 'none'
  const clientSecret = manual && clientAuth !== 'none'
  const connectionChanged = !saved || Boolean(secret) || Object.entries(settings).some(
    ([key, val]) => key !== 'description' && key !== 'use_in_chats' && val !== (saved.config[key] ?? ''),
  )
  const needsSignIn = oauth && (connectionChanged || !saved?.oauth_connected)
  const field = (key: string, label: string, options: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <div>
      <Label htmlFor={id + key} required={options.required}>{label}</Label>
      <Input id={id + key} value={value(key)} onChange={(event) => change(key, event.target.value)} {...options} />
    </div>
  )

  async function save(event: React.FormEvent) {
    event.preventDefault()
    const controller = new AbortController()
    request.current = controller
    setBusy(true)
    setError('')
    try {
      // Hidden OAuth values are discarded when changing to a different auth method.
      const config: Record<string, string | boolean> = {
        url: value('url').trim(), description: value('description'), auth_type: value('auth_type'),
        use_in_chats: Boolean(settings.use_in_chats),
      }
      if (apiKey) config.api_key_header = value('api_key_header')
      if (oauth) {
        config.oauth_client = value('oauth_client') || 'automatic'
        if (manual) {
          config.client_id = value('client_id')
          config.client_auth_method = clientAuth
        }
        for (const [key] of endpoints) {
          if (!manual || key !== 'registration_url') config[key] = value(key)
        }
      }
      const input = { name: name.trim(), config, auth_secret: secret, trust_server: trusted }
      const row = saved
        ? await updateConnector(workspaceId, saved.id, input)
        : await createConnector(workspaceId, { ...input, connector_type: 'custom_mcp' })
      setSaved(row)
      setSettings(row.config)
      onSave(row)
      setSecret('')
      if (oauth && !row.oauth_connected) {
        for await (const message of signInConnector(workspaceId, row.id, controller.signal)) {
          if (message.url) setAuthorization(message.url)
          if (message.error) throw new Error(message.error)
          if (message.connector) {
            onSave(message.connector)
            onClose()
            return
          }
        }
        if (!controller.signal.aborted) throw new Error('Sign-in ended early. Please try again.')
      } else {
        const tested = await testConnector(workspaceId, row.id)
        setSaved(tested)
        onSave(tested)
        if (tested.status === 'error') throw new Error(tested.last_error || 'The server did not answer.')
        onClose()
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        const message = failure instanceof Error && failure.name !== 'AxiosError' ? failure.message : null
        setError(axiosDetail(failure) ?? message ?? 'Could not save or test the connector.')
      }
    } finally {
      setBusy(false)
      setAuthorization('')
    }
  }

  return (
    <Modal
      open
      onClose={busy ? undefined : onClose}
      title={connector ? 'Edit custom MCP server' : 'Add custom MCP server'}
      description="Connect a remote Streamable HTTP server and make its tools available to agents."
      width={advanced && oauth ? 'xl' : 'lg'}
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2" title="Automatically include this connector in your Playground chats">
            <Checkbox checked={Boolean(settings.use_in_chats)} disabled={busy}
              onChange={(checked) => change('use_in_chats', checked)} label="Use in my chats" />
            <span className="text-sm text-ink">Use in my chats</span>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <Button variant="secondary" onClick={busy ? () => request.current?.abort() : onClose}>
              {busy ? 'Cancel' : connector ? 'Close' : 'Back'}
            </Button>
            <Button type="submit" form={id} disabled={busy || (connectionChanged && !trusted)}>
              {busy ? (authorization ? 'Waiting for sign-in…' : 'Testing…') :
                needsSignIn ? 'Save and sign in' : saved ? 'Save and test' : 'Add and test'}
            </Button>
          </div>
        </div>
      }
    >
      <form id={id} onSubmit={(event) => void save(event)} className="space-y-4">
        {error && <div role="alert"><Callout tone="danger">{error}</Callout></div>}
        {authorization && (
          <Callout title="Continue on the provider’s website">
            <p>Keep this dialog open while you sign in in the new tab.</p>
            <a ref={authorizationLink} className="mt-2 inline-flex items-center gap-1 font-medium underline"
              href={authorization} target="_blank" rel="noopener noreferrer">
              Open sign-in <ExternalLink className="size-3" aria-hidden />
            </a>
          </Callout>
        )}
        <fieldset disabled={busy} hidden={Boolean(authorization)} className="space-y-4 min-w-0">
          <div className={advanced && oauth ? 'grid gap-5 md:grid-cols-2' : ''}>
            <div className="space-y-4">
              <div>
                <Label htmlFor={id + 'name'} required>Name</Label>
                <Input id={id + 'name'} value={name} onChange={(event) => setName(event.target.value)}
                  required maxLength={255} placeholder="My MCP server" />
              </div>
              {field('description', 'Description (optional)', { maxLength: 500 })}
              {field('url', 'Server URL', { type: 'url', required: true, placeholder: 'https://example.com/mcp' })}
              <div>
                <Label htmlFor={id + 'auth'}>Authentication</Label>
                <Select id={id + 'auth'} value={value('auth_type')} onChange={(event) => {
                  change('auth_type', event.target.value)
                  setSecret('')
                }}>
                  <option value="none">None</option>
                  <option value="api_key">API key or bearer token</option>
                  <option value="oauth">OAuth · Each person signs in</option>
                </Select>
              </div>
              {apiKey && field('api_key_header', 'API key header', { required: true, maxLength: 64 })}
              {oauth && (
                <div>
                  <Label htmlFor={id + 'client'}>OAuth client</Label>
                  <Select id={id + 'client'} value={value('oauth_client')} onChange={(event) => {
                    change('oauth_client', event.target.value)
                    if (event.target.value === 'manual') setAdvanced(true)
                    setSecret('')
                  }}>
                    <option value="automatic">Register automatically</option>
                    <option value="manual">Use a registered client</option>
                  </Select>
                </div>
              )}
              {manual && (
                <>
                  {field('client_id', 'Client ID', { required: true, maxLength: 512 })}
                  <div>
                    <Label htmlFor={id + 'client-auth'}>Token endpoint authentication</Label>
                    <Select id={id + 'client-auth'} value={clientAuth} onChange={(event) => {
                      change('client_auth_method', event.target.value)
                      setSecret('')
                    }}>
                      <option value="none">Public client (no secret)</option>
                      <option value="client_secret_basic">Client secret · HTTP Basic</option>
                      <option value="client_secret_post">Client secret · Request body</option>
                    </Select>
                  </div>
                  <div className="text-xs text-ink-muted">
                    <p>Register this redirect URL with your OAuth provider.</p>
                    <code className="break-all text-ink">{window.location.origin}/connectors/mcp-callback</code>
                  </div>
                </>
              )}
              {(apiKey || clientSecret) && (
                <div>
                  <Label htmlFor={id + 'secret'} required={!saved?.has_auth}>
                    {apiKey ? 'API key or bearer token' : 'Client secret'}
                  </Label>
                  <Input id={id + 'secret'} type="password" value={secret}
                    onChange={(event) => setSecret(event.target.value)}
                    required={!saved?.has_auth} autoComplete="new-password" maxLength={8192}
                    placeholder={saved?.has_auth ? 'Leave blank to keep saved credential' : undefined} />
                  <p className="mt-1 text-xs text-ink-muted">Stored encrypted. Never shown again.</p>
                </div>
              )}
              {oauth && (
                <Button variant="ghost" size="sm" type="button" aria-expanded={advanced}
                  aria-controls={id + 'advanced'} onClick={() => setAdvanced(!advanced)}>
                  <ChevronDown className={`size-4 transition-transform ${advanced ? 'rotate-180' : ''}`} aria-hidden />
                  Advanced OAuth settings
                </Button>
              )}
            </div>
            {advanced && oauth && (
              <section id={id + 'advanced'} className="space-y-3 rounded-xl border border-line bg-surface-muted p-4">
                <h3 className="text-sm font-semibold text-ink">OAuth endpoints</h3>
                <p className="text-xs text-ink-muted">Endpoints are discovered automatically. Enter URLs to override discovery.</p>
                {endpoints.filter(([key]) => !manual || key !== 'registration_url').map(([key, label]) => (
                  <div key={key}>{field(key, label, { type: 'url', required: manual && key === 'issuer_url' })}</div>
                ))}
                <div className="flex items-center gap-2 text-xs text-ink-muted">
                  <ShieldCheck className="size-4 text-status-success" aria-hidden /> S256 PKCE is always enabled.
                </div>
              </section>
            )}
          </div>
          {connectionChanged && (
            <Callout tone="warning">
              <div className="flex items-start gap-2">
                <Checkbox checked={trusted} onChange={setTrusted} label="I trust this server" />
                <div>
                  <p className="font-medium">I trust this server</p>
                  <p>Its tools can receive data from an agent and may change data in connected services.</p>
                </div>
              </div>
            </Callout>
          )}
        </fieldset>
      </form>
    </Modal>
  )
}
