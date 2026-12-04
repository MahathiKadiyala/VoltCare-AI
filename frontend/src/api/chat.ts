export type AgentName = 'faq' | 'service' | 'enquiry' | 'booking' | 'complaint'

export type ChatStatus =
  | 'completed'
  | 'needs_input'
  | 'awaiting_owner_approval'
  | 'unavailable'

export interface ConversationCredentials {
  conversationId: string
  capabilityToken: string
}

export interface ChatResponse {
  conversation_id: string
  conversation_token: string | null
  assistant_response: string
  agent_name: AgentName | null
  requires_more_information: boolean
  booking_awaiting_owner_approval: boolean
  proposal_reference: string | null
  status: ChatStatus
}

export interface PublicService {
  id: string
  service_code: string
  name: string
  vehicle_category: string
  description: string
  estimated_price_minor: number
  currency: string
  is_sample: boolean
  configuration_source: string
}

type ChatErrorCode =
  | 'invalid_conversation'
  | 'rate_limit'
  | 'request_invalid'
  | 'request_too_large'
  | 'service_unavailable'
  | 'server_error'
  | 'network'
  | 'invalid_response'

const agentNames: AgentName[] = [
  'faq',
  'service',
  'enquiry',
  'booking',
  'complaint',
]

const chatStatuses: ChatStatus[] = [
  'completed',
  'needs_input',
  'awaiting_owner_approval',
  'unavailable',
]
const conversationIdPattern =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const capabilityTokenPattern = /^[A-Za-z0-9_-]{32,128}$/

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
).replace(/\/+$/, '')

export class ChatApiError extends Error {
  readonly status: number | null
  readonly code: ChatErrorCode

  constructor(code: ChatErrorCode, status: number | null = null) {
    super(messageForCode(code))
    this.name = 'ChatApiError'
    this.code = code
    this.status = status
  }
}

function messageForCode(code: ChatErrorCode): string {
  switch (code) {
    case 'invalid_conversation':
      return 'This secure conversation could not be verified. Your message was not submitted. Start a new conversation to continue.'
    case 'rate_limit':
      return 'You have sent messages too quickly. Wait a moment, then retry.'
    case 'request_invalid':
      return 'Please check your message and try again.'
    case 'request_too_large':
      return 'That message is too long. Shorten it and try again.'
    case 'service_unavailable':
      return 'The AI agent is temporarily unavailable. Please retry shortly.'
    case 'server_error':
      return 'The AI agent could not complete that request. Please retry.'
    case 'network':
      return 'We could not confirm whether your message was received. Retrying may create a duplicate if the request reached the service.'
    case 'invalid_response':
      return 'The AI agent returned an unexpected response. Please retry or start a new conversation.'
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isChatResponse(value: unknown): value is ChatResponse {
  if (!isRecord(value)) return false

  const validAgent =
    value.agent_name === null ||
    (typeof value.agent_name === 'string' &&
      agentNames.includes(value.agent_name as AgentName))
  const validToken =
    value.conversation_token === null ||
    (typeof value.conversation_token === 'string' &&
      capabilityTokenPattern.test(value.conversation_token))
  const validReference =
    value.proposal_reference === null ||
    typeof value.proposal_reference === 'string'

  return (
    typeof value.conversation_id === 'string' &&
    conversationIdPattern.test(value.conversation_id) &&
    typeof value.assistant_response === 'string' &&
    validAgent &&
    validToken &&
    validReference &&
    typeof value.requires_more_information === 'boolean' &&
    typeof value.booking_awaiting_owner_approval === 'boolean' &&
    typeof value.status === 'string' &&
    chatStatuses.includes(value.status as ChatStatus)
  )
}

function isPublicService(value: unknown): value is PublicService {
  if (!isRecord(value)) return false
  return (
    typeof value.id === 'string' &&
    typeof value.service_code === 'string' &&
    typeof value.name === 'string' &&
    typeof value.vehicle_category === 'string' &&
    typeof value.description === 'string' &&
    typeof value.estimated_price_minor === 'number' &&
    Number.isFinite(value.estimated_price_minor) &&
    typeof value.currency === 'string' &&
    typeof value.is_sample === 'boolean' &&
    typeof value.configuration_source === 'string'
  )
}

function codeForStatus(status: number): ChatErrorCode {
  if (status === 404) return 'invalid_conversation'
  if (status === 413) return 'request_too_large'
  if (status === 422) return 'request_invalid'
  if (status === 429) return 'rate_limit'
  if (status === 503) return 'service_unavailable'
  return 'server_error'
}

export async function sendChatMessage(
  message: string,
  credentials: ConversationCredentials | null,
): Promise<ChatResponse> {
  const controller = new AbortController()
  const timeoutId = window.setTimeout(() => controller.abort(), 60_000)
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  }
  const requestBody: {
    message: string
    conversation_id?: string
  } = { message }

  if (credentials) {
    headers['X-Conversation-Token'] = credentials.capabilityToken
    requestBody.conversation_id = credentials.conversationId
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}/api/public/chat`, {
      method: 'POST',
      headers,
      body: JSON.stringify(requestBody),
      signal: controller.signal,
    })
  } catch {
    throw new ChatApiError('network')
  } finally {
    window.clearTimeout(timeoutId)
  }

  if (!response.ok) {
    throw new ChatApiError(codeForStatus(response.status), response.status)
  }

  let responseBody: unknown
  try {
    responseBody = await response.json()
  } catch {
    throw new ChatApiError('invalid_response', response.status)
  }

  if (!isChatResponse(responseBody)) {
    throw new ChatApiError('invalid_response', response.status)
  }

  return responseBody
}

export async function fetchPublicServices(
  signal?: AbortSignal,
): Promise<PublicService[]> {
  const controller = new AbortController()
  const timeoutId = window.setTimeout(() => controller.abort(), 15_000)

  if (signal) {
    if (signal.aborted) {
      controller.abort()
    } else {
      signal.addEventListener('abort', () => controller.abort(), { once: true })
    }
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}/api/public/services`, {
      method: 'GET',
      signal: controller.signal,
    })
  } catch {
    throw new ChatApiError('network')
  } finally {
    window.clearTimeout(timeoutId)
  }

  if (!response.ok) {
    throw new ChatApiError(codeForStatus(response.status), response.status)
  }

  let responseBody: unknown
  try {
    responseBody = await response.json()
  } catch {
    throw new ChatApiError('invalid_response', response.status)
  }

  if (!Array.isArray(responseBody) || !responseBody.every(isPublicService)) {
    throw new ChatApiError('invalid_response', response.status)
  }

  return responseBody
}
