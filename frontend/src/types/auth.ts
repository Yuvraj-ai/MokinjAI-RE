export interface User {
  id: string
  email: string
  name: string | null
  avatar_url: string | null
  is_superuser: boolean
  created_at: string
  demo_expires_at?: string | null
  demo_locked_ids?: string[] | null
  /** True only for the legacy live demo (DEMO_MODELS configured). */
  demo_live?: boolean
}

export interface LoginRequest {
  email: string
  password: string
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
}
